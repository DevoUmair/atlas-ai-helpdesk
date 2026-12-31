"""LangGraph flow.

planner -+-> retrieve -> grade -> generate -> verify   (policy questions)
               +-> lookup                                    (read-only tools)
               +-> confirm (pauses) -> runs the action       (actions)

The signed-in user is passed in the run config, never stored in the state, so a
paused run that resumes later uses the user's current permissions.
"""
import logging
import re
from datetime import date
from functools import lru_cache
from typing import TypedDict

from fastapi import HTTPException
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.services import library
from app.guardrails import moderation, nemo
from app.agent import router, tool_gateway
from app.core.db import checkpoint_pool
from app.guardrails.pii import mask
from app.guardrails.rules import check_output, safe_passages
from app.rag import checks
from app.rag.llm import answer, rewrite_question
from app.rag.retrieval import retrieve as search_documents
from app.tools import hr, tickets

log = logging.getLogger(__name__)

NO_EVIDENCE = 'I could not find that in the documents available to your department.'
UNSUPPORTED = ('I could not confirm that answer from the documents, so I have not shown it. '
               'Please check the source documents or rephrase your question.')
BLOCKED = 'The response was blocked by the sensitive-data output guardrail.'
UNCHECKED = 'The safety check is unavailable, so the answer was withheld. Please try again.'
DENIED = 'You do not have access to do that. Only the admin can upload, change or delete data.'
DOCUMENT_ACTIONS = ('delete_document', 'publish_document', 'change_audience')


class State(TypedDict, total=False):
    question: str
    history: list
    query: str
    plan: dict
    passages: list
    answer: str
    sources: list
    status: str


def _user(config):
    return config['configurable']['principal']


def planner(state: State, config: RunnableConfig):
    user = _user(config)
    wanted = router.plan(state['question'], user.admin).model_dump(mode='json')
    if wanted['intent'] in DOCUMENT_ACTIONS:
        # Resolve the document here, so the confirmation and the action use the same one.
        matches = library.find(user, wanted['document'])
        if len(matches) == 1:
            wanted['document_id'], wanted['document'] = matches[0]['id'], matches[0]['title']
        else:
            titles = ', '.join(m['title'] for m in matches)
            wanted = {**wanted, 'intent': 'unclear', 'question': f'Which one do you mean: {titles}? Use its full name.'
                      if matches else 'I could not find that document. Check its name on the Documents page.'}
    return {'plan': wanted}


def route(state: State):
    intent = state['plan']['intent']
    if intent in ('request_leave', 'create_ticket', *DOCUMENT_ACTIONS):
        return 'confirm'
    if intent == 'policy':
        return 'retrieve'
    return 'lookup'


def _search(user, query):
    """Permitted passages, without injected instructions or personal data."""
    return [{**p, 'content': mask(p['content'])} for p in safe_passages(search_documents(user, query))]


def retrieve(state: State, config: RunnableConfig):
    user = _user(config)
    question = state['question']
    query = rewrite_question(question, state.get('history', []))
    passages = _search(user, query)
    if not passages and query != question:  # one retry with the original wording
        passages = _search(user, question)
    return {'query': query, 'passages': passages}


def grade(state: State, config: RunnableConfig):
    """Drop passages that do not help; if none are left, search once more with other words."""
    query = state['query']
    passages = checks.relevant(query, state['passages'])
    if not passages:
        reworded = checks.reword(query)
        if reworded:
            passages = checks.relevant(query, _search(_user(config), reworded))
    sources = [{'index': i + 1, 'document_id': p['document_id'], 'title': p['title'], 'page': p['page'],
                'section': p['section'], 'excerpt': p['content'][:320]} for i, p in enumerate(passages)]
    return {'passages': passages, 'sources': sources}


def _evidence(passages):
    return '\n\n'.join(f'[{i + 1}] {p["title"]}, page {p["page"]}, {p["section"]}: {p["content"]}'
                       for i, p in enumerate(passages))


def generate(state: State):
    if not state['passages']:
        return {'answer': NO_EVIDENCE, 'status': 'no_evidence', 'sources': []}
    text = answer(state['question'], _evidence(state['passages']), state.get('history', []))
    return {'answer': text, 'status': 'answered'}


def strip_invalid_citations(text: str, count: int) -> str:
    # Some models write citations as 【1】 or 【1†source】, which the output rail rejects.
    text = re.sub(r'【(\d+)[^】]*】', r'[\1]', text)
    return re.sub(r'\[(\d+)\]', lambda m: m.group(0) if 1 <= int(m.group(1)) <= count else '', text)


def verify(state: State, config: RunnableConfig):
    text = strip_invalid_citations(state['answer'], len(state.get('sources', [])))
    if state.get('status') == 'no_evidence':
        return {'answer': text}
    try:
        if check_output(text) != text or not nemo.allowed(text, 'output', state['question']):
            moderation.record(_user(config), 'blocked_answer', state['question'])
            return {'answer': BLOCKED, 'status': 'guardrail_blocked', 'sources': []}
        if not checks.grounded(text, _evidence(state['passages'])):
            log.warning('An answer was withheld because the passages did not support it')
            return {'answer': UNSUPPORTED, 'status': 'guardrail_blocked', 'sources': []}
    except nemo.Unavailable:
        return {'answer': UNCHECKED, 'status': 'guardrail_blocked', 'sources': []}
    return {'answer': mask(text)}


def _reply(text, status='answered'):
    """Replies built from database records get the same secret and personal-data checks."""
    return {'answer': mask(check_output(text)), 'status': status, 'sources': []}


def lookup(state: State, config: RunnableConfig):
    user, wanted = _user(config), state['plan']
    status = 'answered'
    if wanted['intent'] == 'denied':
        moderation.record(user, 'access_denied', state['question'])
        text, status = DENIED, 'denied'
    elif wanted['intent'] == 'upload_help':
        text = 'To upload or replace a file, use the Documents page. I can delete, publish or change who sees a document.'
    elif wanted['intent'] == 'users_help':
        text = 'Manage accounts on the Users page.'
    elif wanted['intent'] == 'unclear':
        text = wanted['question'] or 'Could you give me a few more details?'
    elif wanted['intent'] == 'leave_balance':
        try:
            rows = tool_gateway.run(user, 'leave_balance', 'chat', lambda: hr.get_my_leave_balance(user))
        except tool_gateway.Denied as exc:
            return _reply(str(exc), 'denied')
        text = '\n'.join(f"- {r['year']} {r['leave_type']} leave: {r['remaining_days']} of {r['total_days']} days "
                         f"available ({r['used_days']} used, {r['pending_days']} awaiting approval)"
                         for r in rows) or 'No leave balance is set up for you.'
    else:
        try:
            rows = tool_gateway.run(user, 'ticket_status', 'chat',
                                    lambda: tickets.check_ticket_status(user, wanted.get('ticket_id')))
        except tool_gateway.Denied as exc:
            return _reply(str(exc), 'denied')
        text = '\n'.join(f"- Ticket #{r['id']}: {r['title']} ({r['status']})" for r in rows) or 'You have no tickets.'
    return _reply(text, status)


def confirm(state: State, config: RunnableConfig):
    """Pause for the user's confirmation, then act exactly once."""
    wanted = state['plan']
    if wanted['intent'] == 'request_leave':
        start = date.fromisoformat(wanted['start_date'])
        end = date.fromisoformat(wanted['end_date'] or wanted['start_date'])
        summary = f"Request {wanted['leave_type']} leave from {start:%d %B %Y} to {end:%d %B %Y}"
        try:
            hr.check_dates(start, end, wanted['leave_type'], date.today())
        except ValueError as exc:
            return {'answer': str(exc), 'status': 'answered', 'sources': []}
    elif wanted['intent'] == 'delete_document':
        summary = f"Permanently delete \"{wanted['document']}\" from S3 and search"
    elif wanted['intent'] == 'publish_document':
        summary = f"Publish \"{wanted['document']}\""
    elif wanted['intent'] == 'change_audience':
        summary = f"Change who can read \"{wanted['document']}\" to {wanted['audience']}"
    else:
        title = (wanted['title'] or state['question'])[:120]
        summary = f'Raise a helpdesk ticket: {title}'

    # Never ask someone to confirm what they may not do. This runs again on resume,
    # so a permission removed while paused blocks the action.
    try:
        tool_gateway.check(_user(config), wanted['intent'], 'chat')
    except tool_gateway.Denied as exc:
        return _reply(str(exc), 'denied')

    # Apart from recording a refusal, nothing with side effects may run above this line.
    decision = interrupt({'tool': wanted['intent'], 'summary': summary})
    if not decision.get('confirmed'):
        return {'answer': 'Cancelled. Nothing was changed.', 'status': 'cancelled', 'sources': []}

    user, key = _user(config), config['configurable']['thread_id']

    def act():
        if wanted['intent'] == 'request_leave':
            result = hr.request_leave(user, start, end, wanted['leave_type'], key)
            return f"Leave request sent for {result['days']} working day(s). The admin needs to approve it."
        if wanted['intent'] == 'delete_document':
            library.delete(user, wanted['document_id'])
            return f"Deleted \"{wanted['document']}\"."
        if wanted['intent'] == 'publish_document':
            library.publish(user, wanted['document_id'])
            return f"Published \"{wanted['document']}\"."
        if wanted['intent'] == 'change_audience':
            library.change_audience(user, wanted['document_id'], wanted['audience'])
            return f"\"{wanted['document']}\" is now visible to {wanted['audience']}."
        result = tickets.create_ticket(user, title, wanted['description'] or state['question'], key)
        return f"Ticket #{result['id']} created: {result['title']}."

    status = 'answered'
    try:
        text = tool_gateway.run(user, wanted['intent'], 'chat', act, confirmed=True)
    except tool_gateway.Denied as exc:
        text, status = str(exc), 'denied'
    except ValueError as exc:
        text = str(exc)
    except HTTPException as exc:  # includes "you do not have access"
        text = exc.detail
    return _reply(text, status)


def build_graph(checkpointer):
    graph = StateGraph(State)
    for name, node in (('planner', planner), ('retrieve', retrieve), ('grade', grade),
                       ('generate', generate),
                       ('verify', verify), ('lookup', lookup), ('confirm', confirm)):
        graph.add_node(name, node)
    graph.add_edge(START, 'planner')
    graph.add_conditional_edges('planner', route, ['retrieve', 'lookup', 'confirm'])
    graph.add_edge('retrieve', 'grade')
    graph.add_edge('grade', 'generate')
    graph.add_edge('generate', 'verify')
    for node in ('verify', 'lookup', 'confirm'):
        graph.add_edge(node, END)
    return graph.compile(checkpointer=checkpointer)


@lru_cache(maxsize=1)
def app_graph():
    from langgraph.checkpoint.postgres import PostgresSaver
    saver = PostgresSaver(checkpoint_pool())
    saver.setup()
    return build_graph(saver)


def _config(user, thread_id):
    return {'configurable': {'principal': user, 'thread_id': thread_id}, 'recursion_limit': 15}


def _result(graph, state, thread_id):
    if state.get('__interrupt__'):
        payload = state['__interrupt__'][0].value
        return {'status': 'needs_confirmation', 'sources': [], 'action_id': thread_id, **payload,
                'answer': f"{payload['summary']}. Shall I go ahead?"}
    graph.checkpointer.delete_thread(thread_id)  # finished runs are not kept
    return {'answer': state['answer'], 'sources': state.get('sources', []), 'status': state.get('status', 'answered')}


class _Progress(BaseCallbackHandler):
    """Tells the caller which step of the graph is starting."""

    def __init__(self, report):
        self.report = report

    def on_chain_start(self, serialized, inputs, *, metadata=None, **kwargs):
        step = (metadata or {}).get('langgraph_node')
        if step and step == kwargs.get('name'):
            self.report(step)


def chat(user, question, history, thread_id, report=None):
    graph, config = app_graph(), _config(user, thread_id)
    if report:
        config['callbacks'] = [_Progress(report)]
    try:
        state = graph.invoke({'question': question, 'history': history}, config)
    except Exception:
        graph.checkpointer.delete_thread(thread_id)  # a failed question is simply asked again
        raise
    return _result(graph, state, thread_id)


def resume(user, thread_id, confirmed: bool):
    graph = app_graph()
    state = graph.invoke(Command(resume={'confirmed': confirmed}), _config(user, thread_id))
    return _result(graph, state, thread_id)
