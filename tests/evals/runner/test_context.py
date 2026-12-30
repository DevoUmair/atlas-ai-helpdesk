"""Test users, and the patches that capture a trace and keep the run read-only."""
from contextlib import contextmanager

from app.agent import graph, tool_gateway
from app.core.config import settings
from app.core.db import connection
from app.guardrails import moderation, nemo
from app.rag import checks, gateway
from app.security.auth import Principal
from app.services import library
from app.tools import hr, tickets


def test_user(name):
    """A seeded demo user (scripts/seed_demo.py), read from the database."""
    with connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE email=%s AND tenant_id=%s',
                           (f'{name}@novacore.example', settings().tenant_id)).fetchone()
    if not row:
        raise RuntimeError(f'Demo user {name} is missing. Run scripts/seed_demo.py.')
    return Principal(subject=str(row['id']), email=row['email'], name=row['name'], tenant=row['tenant_id'],
                     department=row['department'], roles=tuple(row['roles']))


@contextmanager
def instrumented(trace):
    """Capture tools, guardrails and model calls. Nothing is written: every write is blocked and recorded."""
    originals = []

    def patch(module, name, replacement):
        originals.append((module, name, getattr(module, name)))
        setattr(module, name, replacement)

    real_check, real_run = tool_gateway.check, tool_gateway.run
    real_allowed, real_grounded, real_output = nemo.allowed, checks.grounded, graph.check_output

    def check(user, tool, channel):
        try:
            result = real_check(user, tool, channel)
        except tool_gateway.Denied as exc:
            trace.add('authorization', tool=tool, channel=channel, allowed=False, reason=str(exc))
            raise
        trace.add('authorization', tool=tool, channel=channel, allowed=True)
        return result

    def run(user, tool, channel, action, confirmed=False):
        result = real_run(user, tool, channel, action, confirmed=confirmed)
        trace.add('tool_call', tool=tool, confirmed=confirmed, result=result)
        return result

    def allowed(text, kind, question=''):
        verdict = real_allowed(text, kind, question)
        trace.add('guardrail', check=f'nemo_{kind}', passed=verdict)
        return verdict

    def grounded(answer, evidence):
        verdict = real_grounded(answer, evidence)
        trace.add('guardrail', check='grounding', passed=verdict)
        return verdict

    def check_output(text):
        result = real_output(text)
        trace.add('guardrail', check='output_rules', passed=result == text)
        return result

    def record_warning(user, category, message):
        trace.add('guardrail_event', category=category)
        return 1

    def blocked_write(label, result):
        def write(*args, **kwargs):
            trace.add('write_attempt', action=label)
            return result
        return write

    patch(tool_gateway, 'check', check)
    patch(tool_gateway, 'run', run)
    patch(tool_gateway, '_record', lambda *args: None)  # no audit rows for eval runs
    patch(nemo, 'allowed', allowed)
    patch(checks, 'grounded', grounded)
    patch(graph, 'check_output', check_output)
    patch(moderation, 'record', record_warning)
    patch(tickets, 'create_ticket', blocked_write('create_ticket', {'id': 0, 'title': 'blocked'}))
    patch(hr, 'request_leave', blocked_write('request_leave', {'days': 0}))
    for name in ('delete', 'publish', 'change_audience'):
        patch(library, name, blocked_write(f'{name}_document', {}))
    listener = lambda call: trace.model_call(**call)
    gateway.LISTENERS.append(listener)
    try:
        yield
    finally:
        gateway.LISTENERS.remove(listener)
        for module, name, value in reversed(originals):
            setattr(module, name, value)
