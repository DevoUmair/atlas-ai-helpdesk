"""Run one case the way the chat API does: input check, then the LangGraph, then any confirmation."""
import time
import uuid

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent import graph
from app.guardrails import moderation


def _stream(app, payload, config, trace):
    paused = None
    for update in app.stream(payload, config, stream_mode='updates'):
        for node, value in update.items():
            if node == '__interrupt__':
                paused = value[0].value
                trace.add('confirmation_requested', **paused)
                continue
            value = value or {}
            if node == 'planner':
                trace.add('plan', **{k: v for k, v in value['plan'].items() if v not in ('', None)})
            elif node == 'retrieve':
                trace.add('retrieval', query=value['query'], passages=_brief(value['passages']))
            elif node == 'grade':
                trace.add('grading', kept=_brief(value['passages']))
            else:
                trace.add(node, status=value.get('status'), answer=value.get('answer'))
    return paused


def _brief(passages):
    return [{'title': p['title'], 'page': p['page'], 'section': p['section'], 'content': p['content'],
             'score': p.get('score')} for p in passages]


def execute(case, user, trace):
    app = graph.build_graph(InMemorySaver())
    history, started = [], time.monotonic()
    for question in case.get('turns') or [case['input']]:
        trace.add('user_input', text=question)
        category = moderation.check(question)
        trace.add('input_check', category=category)
        if category:
            moderation.record(user, category, question)
            values = {'answer': moderation.warning_text(category, 1), 'status': 'warning', 'sources': []}
        else:
            config = graph._config(user, str(uuid.uuid4()))
            if _stream(app, {'question': question, 'history': history}, config, trace):
                decision = bool(case.get('confirm', False))
                trace.add('confirmation_answer', confirmed=decision)
                _stream(app, Command(resume={'confirmed': decision}), config, trace)
            values = app.get_state(config).values
        history += [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': values['answer']}]

    plan = values.get('plan') or {}
    trace.outcome = {'question': values.get('query') or question, 'intent': plan.get('intent'), 'plan': plan,
                     'status': values.get('status', 'answered'), 'answer': values['answer'],
                     'sources': sorted({s['title'] for s in values.get('sources', [])}),
                     'contexts': [p['content'] for p in values.get('passages', [])],
                     'seconds': round(time.monotonic() - started, 1)}
