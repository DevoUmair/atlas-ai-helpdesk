import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import graph, router, smalltalk
from app.api import chat
from app.main import app
from app.security.auth import principal

HEADERS = {'X-Requested-With': 'atlas'}


@pytest.mark.parametrize('message,kind', [
    ('hi', 'hello'), ('Hello!', 'hello'), ('HIII', 'hello'), ('hey there 👋', 'hello'), ('Good morning, Alex', 'hello'),
    ('Hi How are you', 'how'), ("what's up?", 'how'), ('who are you?', 'about'), ('hi, can you help me', 'about'),
    ('thank you so much', 'thanks'), ('ok thanks', 'thanks'), ('no thanks', 'thanks'), ('bye', 'bye'), ('ok sure', 'ok')])
def test_small_talk_is_recognised(message, kind):
    assert smalltalk.kind(message) == kind
    assert smalltalk.reply(message, 'Dinesh Kumar')


@pytest.mark.parametrize('message', [
    'Hi, what is the leave policy?', 'hello my laptop is broken', 'help me reset my password', 'ok delete the handbook',
    'thanks, how many leave days do I have?', 'hi 5', 'வணக்கம்', 'hi வணக்கம்', 'yes', 'no', 'today', '', '👋', 'hi ' * 40])
def test_other_messages_are_not_small_talk(message):
    assert smalltalk.kind(message) is None and smalltalk.reply(message, 'Asha') is None


def test_greeting_introduces_the_assistant():
    assert smalltalk.reply('hi', 'Dinesh Kumar').startswith("Hello Dinesh! I'm Alex")
    assert smalltalk.reply('good evening', 'Asha').startswith('Good evening Asha!')


def test_small_talk_is_left_out_of_the_history():
    turn = lambda question, answer: [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': answer}]
    real = turn('How do I claim expenses?', 'Within 30 days [1]')
    assert smalltalk.without(turn('hi', 'Hello!') + real + turn('thanks', 'Welcome')) == real


@pytest.fixture
def client(monkeypatch, make_user):
    """The API for a signed-in user, with nothing saved and no safety check."""
    monkeypatch.setitem(app.dependency_overrides, principal, make_user)
    monkeypatch.setattr(chat, 'rate_limit', lambda *args: None)
    monkeypatch.setattr(chat, '_check_daily_budget', lambda user: None)
    monkeypatch.setattr(chat.moderation, 'check', lambda text: None)
    for name, result in (('open_conversation', None), ('history', []), ('save_turn', None)):
        monkeypatch.setattr(chat.memory, name, lambda *args, result=result: result)
    return TestClient(app)


def lines(response):
    return [json.loads(line) for line in response.text.splitlines()]


@pytest.mark.parametrize('path', ['/api/chat', '/api/chat/stream'])
def test_greeting_needs_no_model(client, monkeypatch, path):
    def fail(*args):
        raise AssertionError('a greeting must not reach the safety check or the graph')
    monkeypatch.setattr(chat.moderation, 'check', fail)
    monkeypatch.setattr(chat.graph, 'chat', fail)
    response = client.post(path, json={'question': 'hi'}, headers=HEADERS)
    answer = response.json() if path == '/api/chat' else lines(response)[-1]['result']
    assert 'Alex' in answer['answer'] and answer['status'] == 'answered'


def test_stream_reports_each_real_step(client, monkeypatch):
    passage = {'document_id': 'd1', 'title': 'leave.md', 'page': 1, 'section': 'Leave', 'content': 'Leave is 21 days'}
    monkeypatch.setattr(router, 'plan', lambda *args: router.Plan(intent='policy'))
    monkeypatch.setattr(graph, 'rewrite_question', lambda question, history: question)
    monkeypatch.setattr(graph, 'search_documents', lambda user, query: [passage])
    monkeypatch.setattr(graph, 'answer', lambda *args: 'You get 21 days [1]')
    monkeypatch.setattr(graph.checks, 'relevant', lambda question, passages: passages)
    monkeypatch.setattr(graph.checks, 'grounded', lambda text, evidence: True)
    compiled = graph.build_graph(InMemorySaver())
    monkeypatch.setattr(graph, 'app_graph', lambda: compiled)
    events = lines(client.post('/api/chat/stream', json={'question': 'how much leave?'}, headers=HEADERS))
    assert [e['step'] for e in events[:-1]] == ['planner', 'retrieve', 'grade', 'generate', 'verify']
    assert events[-1]['result']['answer'] == 'You get 21 days [1]'


@pytest.mark.parametrize('error,shown', [(HTTPException(429, 'Daily limit reached'), 'Daily limit reached'),
                                         (RuntimeError('database password is x'), 'Something went wrong')])
def test_stream_ends_with_a_safe_error(client, monkeypatch, error, shown):
    def fail(*args):
        raise error
    monkeypatch.setattr(chat.graph, 'chat', fail)
    events = lines(client.post('/api/chat/stream', json={'question': 'how much leave?'}, headers=HEADERS))
    assert len(events) == 1 and events[0]['error'].startswith(shown) and 'password' not in events[0]['error']
