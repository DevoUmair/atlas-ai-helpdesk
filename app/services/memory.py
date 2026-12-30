"""Conversation memory that only its owner can read or continue."""
import uuid

from fastapi import HTTPException

from app.security.auth import Principal
from app.core.config import settings
from app.core.db import connection

HIDDEN = '[Hidden: you no longer have access to a document used in this answer.]'


def open_conversation(user: Principal, conversation_id: uuid.UUID):
    """Create the conversation for this user, or confirm they own it."""
    with connection() as conn:
        # Messages saved before ownership existed are never claimable.
        conn.execute('''INSERT INTO conversations(id,tenant_id,user_id)
                        SELECT %s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM chat_messages WHERE conversation_id=%s)
                        ON CONFLICT (id) DO NOTHING''',
                     (conversation_id, user.tenant, user.subject, conversation_id))
        owned = conn.execute('SELECT 1 FROM conversations WHERE id=%s AND user_id=%s AND tenant_id=%s',
                             (conversation_id, user.subject, user.tenant)).fetchone()
    if not owned:
        raise HTTPException(404, 'Conversation not found')


def messages(user: Principal, conversation_id: uuid.UUID, limit: int):
    """Most recent messages, hiding answers based on documents the user can no longer read."""
    with connection() as conn:
        rows = conn.execute('''SELECT role,content,source_ids,created_at FROM (
                SELECT * FROM chat_messages WHERE tenant_id=%s AND conversation_id=%s ORDER BY id DESC LIMIT %s
            ) recent ORDER BY id ASC''', (user.tenant, conversation_id, limit)).fetchall()
        used = list({i for r in rows for i in r['source_ids']})
        readable = {str(r['id']) for r in conn.execute(
            '''SELECT id FROM documents WHERE id::text=ANY(%s) AND status='published' AND allowed_groups && %s::text[]''',
            (used, list(user.groups))).fetchall()} if used else set()
    return [{'role': r['role'], 'created_at': r['created_at'],
             'content': r['content'] if set(r['source_ids']) <= readable else HIDDEN} for r in rows]


def history(user: Principal, conversation_id: uuid.UUID):
    rows = messages(user, conversation_id, settings().memory_turns * 2)
    return [{'role': r['role'], 'content': r['content']} for r in rows if r['content'] != HIDDEN]


def save_message(conn, tenant, conversation_id, role, content, source_ids=()):
    conn.execute('''INSERT INTO chat_messages(tenant_id,conversation_id,role,content,source_ids)
                    VALUES (%s,%s,%s,%s,%s)''', (tenant, conversation_id, role, content, list(source_ids)))


def save_turn(user: Principal, conversation_id: uuid.UUID, question: str, response: str, source_ids=()):
    with connection() as conn:
        save_message(conn, user.tenant, conversation_id, 'user', question)
        save_message(conn, user.tenant, conversation_id, 'assistant', response, source_ids)
