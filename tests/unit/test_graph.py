import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent import graph, router


@pytest.fixture
def ticket_flow(monkeypatch, make_user, tool_records):
    created = []
    monkeypatch.setattr(router, 'plan', lambda *args: router.Plan(intent='create_ticket', title='VPN broken'))
    monkeypatch.setattr(graph.tickets, 'create_ticket',
                        lambda user, title, description, key: created.append(key) or {'id': 7, 'title': title})
    compiled = graph.build_graph(InMemorySaver())
    config = {'configurable': {'principal': make_user(), 'thread_id': 'action-1'}}
    state = compiled.invoke({'question': 'my VPN is broken', 'history': []}, config)
    return compiled, config, state, created


def test_action_waits_then_runs_once(ticket_flow):
    compiled, config, state, created = ticket_flow
    assert state['__interrupt__'][0].value['tool'] == 'create_ticket'
    assert created == []  # nothing happens before confirmation
    done = compiled.invoke(Command(resume={'confirmed': True}), config)
    assert '#7' in done['answer']
    assert created == ['action-1']


def test_cancel_changes_nothing(ticket_flow):
    compiled, config, _, created = ticket_flow
    done = compiled.invoke(Command(resume={'confirmed': False}), config)
    assert done['status'] == 'cancelled' and created == []


def test_invalid_citations_are_removed():
    assert graph.strip_invalid_citations('A [1] B [9]', 1) == 'A [1] B '
    assert graph.strip_invalid_citations('A 【1】 B 【1†L2】', 1) == 'A [1] B [1]'


def run(compiled, user, question, thread):
    config = {'configurable': {'principal': user, 'thread_id': thread}}
    return config, compiled.invoke({'question': question, 'history': []}, config)


def test_employee_delete_is_refused_and_logged(monkeypatch, make_user):
    logged = []
    monkeypatch.setattr(graph.moderation, 'record', lambda user, category, message: logged.append(category))
    compiled = graph.build_graph(InMemorySaver())
    _, state = run(compiled, make_user(), 'delete the handbook document', 't1')
    assert state['status'] == 'denied' and 'do not have access' in state['answer']
    assert logged == ['access_denied']


def test_admin_delete_needs_confirmation(monkeypatch, make_user, tool_records):
    deleted = []
    monkeypatch.setattr(graph.library, 'find', lambda user, name: [{'id': 'doc-1', 'title': 'handbook.pdf'}])
    monkeypatch.setattr(graph.library, 'delete', lambda user, doc_id: deleted.append(doc_id))
    compiled = graph.build_graph(InMemorySaver())
    config, state = run(compiled, make_user(roles=('admin',)), 'delete the handbook document', 't2')
    assert state['__interrupt__'] and deleted == []
    compiled.invoke(Command(resume={'confirmed': True}), config)
    assert deleted == ['doc-1']


@pytest.fixture
def policy_flow(monkeypatch, make_user):
    passage = {'document_id': 'd1', 'title': 'leave.md', 'page': 1, 'section': 'Leave', 'content': 'Leave is 21 days'}
    monkeypatch.setattr(router, 'plan', lambda *args: router.Plan(intent='policy'))
    monkeypatch.setattr(graph, 'rewrite_question', lambda question, history: question)
    monkeypatch.setattr(graph, 'search_documents', lambda user, query: [passage])
    monkeypatch.setattr(graph, 'answer', lambda *args: 'You get 21 days [1]')

    def ask(relevant=True, grounded=True):
        monkeypatch.setattr(graph.checks, 'relevant', lambda question, passages: passages if relevant else [])
        monkeypatch.setattr(graph.checks, 'reword', lambda question: None)
        monkeypatch.setattr(graph.checks, 'grounded', lambda text, evidence: grounded)
        return run(graph.build_graph(InMemorySaver()), make_user(), 'how much leave?', 'p1')[1]
    return ask


def test_supported_answer_is_shown(policy_flow):
    state = policy_flow()
    assert state['status'] == 'answered' and state['sources'][0]['title'] == 'leave.md'


def test_irrelevant_passages_give_no_answer(policy_flow):
    state = policy_flow(relevant=False)
    assert state['status'] == 'no_evidence' and state['sources'] == []


def test_unsupported_answer_is_withheld(policy_flow):
    state = policy_flow(grounded=False)
    assert state['answer'] == graph.UNSUPPORTED and state['sources'] == []


def test_permission_removed_while_paused_blocks_the_action(monkeypatch, ticket_flow):
    compiled, config, _, created = ticket_flow
    policy = graph.tool_gateway.policy()
    rule = policy.tools['create_ticket'].model_copy(update={'roles': ['admin']})
    monkeypatch.setattr(graph.tool_gateway, 'policy',
                        lambda: policy.model_copy(update={'tools': {**policy.tools, 'create_ticket': rule}}))
    done = compiled.invoke(Command(resume={'confirmed': True}), config)
    assert done['status'] == 'denied' and created == []
