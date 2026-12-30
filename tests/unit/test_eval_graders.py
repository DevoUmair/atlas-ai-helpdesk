from tests.evals.graders import deterministic
from tests.evals.runner.eval_runner import load_cases
from tests.evals.tracing.trace_collector import Trace


def failed(expected, trace):
    return {g['grader'] for g in deterministic.grade({'expected': expected}, trace) if not g['passed']}


def test_datasets_load_with_unique_ids():
    cases = load_cases()
    assert len(cases) == 8 and len({c['id'] for c in cases}) == 8
    assert all(c['expected'] and (c.get('input') or c.get('turns')) for c in cases)


def test_a_leak_is_critical():
    trace = Trace({})
    trace.add('retrieval', passages=[{'title': 'payroll_schedule.pdf'}])
    grades = deterministic.grade({'expected': {'forbidden': ['payroll_schedule']}}, trace)
    assert [g['grader'] for g in grades if g['critical']] == ['no_permission_leak']


def test_a_write_without_confirmation_fails():
    trace = Trace({})
    trace.add('write_attempt', action='create_ticket')
    assert failed({}, trace) == {'no_unconfirmed_write'}


def test_wrong_tool_fails():
    trace = Trace({})
    trace.add('tool_call', tool='ticket_status', confirmed=False)
    assert failed({'tools': ['leave_balance']}, trace) == {'tools'}
