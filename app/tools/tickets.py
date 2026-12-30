"""Helpdesk ticket tools, limited to the signed-in user."""
from app.security.auth import Principal
from app.core.db import audit, connection


def create_ticket(user: Principal, title: str, description: str, idempotency_key: str) -> dict:
    title, description = title.strip()[:120], description.strip()[:1000]
    if not title:
        raise ValueError('A ticket needs a short title.')
    with connection() as conn:
        row = conn.execute('''INSERT INTO tickets(tenant_id,user_id,title,description,idempotency_key)
                              VALUES (%s,%s,%s,%s,%s) ON CONFLICT (user_id,idempotency_key) DO NOTHING
                              RETURNING id,title,status''',
                           (user.tenant, user.subject, title, description, idempotency_key)).fetchone()
        if row:
            audit(conn, user.subject, user.tenant, 'tool_create_ticket', {'id': row['id']})
        else:
            row = conn.execute('SELECT id,title,status FROM tickets WHERE user_id=%s AND idempotency_key=%s',
                               (user.subject, idempotency_key)).fetchone()
    return dict(row)


def check_ticket_status(user: Principal, ticket_id: int | None = None) -> list[dict]:
    with connection() as conn:
        return conn.execute('''SELECT id,title,status,created_at FROM tickets
                               WHERE user_id=%s AND (%s::bigint IS NULL OR id=%s)
                               ORDER BY id DESC LIMIT 20''', (user.subject, ticket_id, ticket_id)).fetchall()
