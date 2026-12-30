"""Chat, confirmation of actions, conversation history and feedback."""
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.agent import graph
from app.core.config import settings
from app.core.db import connection
from app.core.limits import idempotent, rate_limit
from app.guardrails import moderation, nemo
from app.security.auth import Principal, principal
from app.services import memory

router = APIRouter(prefix='/api')


class Ask(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    conversation_id: uuid.UUID | None = None


class Feedback(BaseModel):
    rating: int = Field(ge=-1, le=1)
    note: str = Field(default='', max_length=500)


class Confirmation(BaseModel):
    confirmed: bool


def _check_daily_budget(user: Principal):
    with connection() as conn:
        used = conn.execute('''SELECT count(*) AS total FROM chat_messages m JOIN conversations c ON c.id=m.conversation_id
                               WHERE c.user_id=%s AND m.role='user' AND m.created_at>now()-interval '1 day' ''',
                            (user.subject,)).fetchone()['total']
    if used >= settings().daily_chat_limit:
        raise HTTPException(429, 'You have reached your daily question limit')


@router.post('/chat')
def ask(body: Ask, user: Principal = Depends(principal), idempotency_key: str | None = Header(default=None)):
    rate_limit(f'chat:{user.subject}', settings().chat_per_minute)

    def handle():
        _check_daily_budget(user)
        conversation_id = body.conversation_id or uuid.uuid4()
        try:
            category = moderation.check(body.question)
        except nemo.Unavailable as exc:
            raise HTTPException(503, 'The safety check is unavailable. Please try again shortly.') from exc
        if category:  # warned, logged for the admin, and kept out of the conversation
            warning = moderation.warning_text(category, moderation.record(user, category, body.question))
            return {'answer': warning, 'status': 'warning', 'sources': [], 'conversation_id': str(conversation_id)}
        memory.open_conversation(user, conversation_id)
        history = memory.history(user, conversation_id)
        result = graph.chat(user, body.question, history, str(uuid.uuid4()))
        sources = [s['document_id'] for s in result['sources']]
        memory.save_turn(user, conversation_id, body.question, result['answer'], sources)
        if result['status'] == 'needs_confirmation':
            with connection() as conn:
                conn.execute('''INSERT INTO pending_actions(id,tenant_id,user_id,conversation_id,tool,summary)
                                VALUES (%s,%s,%s,%s,%s,%s)''',
                             (result['action_id'], user.tenant, user.subject, conversation_id,
                              result['tool'], result['summary']))
        return {**result, 'conversation_id': str(conversation_id)}

    return idempotent(user.subject, 'chat', idempotency_key, body.model_dump(mode='json'), handle)


@router.post('/actions/{action_id}/decision')
def decide_action(action_id: uuid.UUID, body: Confirmation, user: Principal = Depends(principal)):
    """Resume a paused graph. Only the person who asked can confirm, and only once."""
    with connection() as conn:
        action = conn.execute('''UPDATE pending_actions SET status='running', updated_at=now()
            WHERE id=%s AND user_id=%s AND (status='pending'
                OR (status='running' AND updated_at<now()-interval '2 minutes')) RETURNING conversation_id''',
                              (str(action_id), user.subject)).fetchone()
    if not action:
        raise HTTPException(404, 'This action is no longer waiting for you')
    try:
        result = graph.resume(user, str(action_id), body.confirmed)
    except Exception:
        with connection() as conn:
            conn.execute("UPDATE pending_actions SET status='pending' WHERE id=%s", (str(action_id),))
        raise
    with connection() as conn:
        conn.execute('UPDATE pending_actions SET status=%s, updated_at=now() WHERE id=%s',
                     ('done' if body.confirmed else 'cancelled', str(action_id)))
        memory.save_message(conn, user.tenant, action['conversation_id'], 'assistant', result['answer'])
    return result


@router.get('/conversations/{conversation_id}/messages')
def conversation_messages(conversation_id: uuid.UUID, user: Principal = Depends(principal)):
    memory.open_conversation(user, conversation_id)
    return {'conversation_id': str(conversation_id), 'messages': memory.messages(user, conversation_id, 100)}


@router.post('/feedback')
def feedback(body: Feedback, user: Principal = Depends(principal)):
    with connection() as conn:
        conn.execute('INSERT INTO feedback(tenant_id,actor,rating,note) VALUES (%s,%s,%s,%s)',
                     (user.tenant, user.subject, body.rating, body.note))
    return {'saved': True}
