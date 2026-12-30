"""Admin-only screens: approvals, guardrail events, metrics and tickets."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.guardrails import nemo
from app.security.auth import Principal, require
from app.core.db import audit, connection
from app.tools import hr

admin = require('admin')
router = APIRouter(prefix='/api/admin')


class Decision(BaseModel):
    approve: bool


@router.post('/leave/{request_id}/decision')
def decide_leave(request_id: uuid.UUID, body: Decision, user: Principal = Depends(admin)):
    return {'status': hr.decide_leave(user, request_id, body.approve)}


@router.get('/approvals')
def approvals(user: Principal = Depends(admin)):
    with connection() as conn:
        signups = conn.execute('''SELECT id,name,email,department,created_at FROM users
                                  WHERE tenant_id=%s AND pending ORDER BY created_at''', (user.tenant,)).fetchall()
        documents = conn.execute('''SELECT id,title,warnings,allowed_groups FROM documents
                                    WHERE tenant_id=%s AND status='review' ORDER BY created_at''',
                                 (user.tenant,)).fetchall()
        open_tickets = conn.execute('''SELECT t.id,t.title,t.description,u.name AS requester,t.created_at
            FROM tickets t JOIN users u ON u.id=t.user_id WHERE t.tenant_id=%s AND t.status='open'
            ORDER BY t.id LIMIT 100''', (user.tenant,)).fetchall()
    return {'signups': signups, 'documents': documents, 'tickets': open_tickets, 'leave': hr.pending_requests(user)}


@router.post('/tickets/{ticket_id}/close')
def close_ticket(ticket_id: int, user: Principal = Depends(admin)):
    with connection() as conn:
        row = conn.execute("UPDATE tickets SET status='closed' WHERE id=%s AND tenant_id=%s RETURNING id",
                           (ticket_id, user.tenant)).fetchone()
        if not row:
            raise HTTPException(404, 'Ticket not found')
        audit(conn, user.subject, user.tenant, 'ticket_closed', {'id': ticket_id})
    return {'status': 'closed'}


@router.get('/guardrails')
def guardrails(user: Principal = Depends(admin)):
    with connection() as conn:
        events = conn.execute('''SELECT user_name,department,category,message,created_at FROM guardrail_events
                                 WHERE tenant_id=%s ORDER BY id DESC LIMIT 200''', (user.tenant,)).fetchall()
        categories = conn.execute('''SELECT category,count(*) AS total FROM guardrail_events WHERE tenant_id=%s
                                     GROUP BY category ORDER BY total DESC''', (user.tenant,)).fetchall()
        people = conn.execute('''SELECT user_name,department,count(*) AS total FROM guardrail_events WHERE tenant_id=%s
                                 GROUP BY user_id,user_name,department ORDER BY total DESC LIMIT 10''',
                              (user.tenant,)).fetchall()
    return {'events': events, 'categories': categories, 'people': people, 'nemo_enabled': nemo.enabled()}


@router.get('/metrics')
def metrics(user: Principal = Depends(admin)):
    with connection() as conn:
        docs = conn.execute('SELECT status,count(*) AS total FROM documents WHERE tenant_id=%s GROUP BY status',
                            (user.tenant,)).fetchall()
        votes = conn.execute('SELECT rating,count(*) AS total FROM feedback WHERE tenant_id=%s GROUP BY rating',
                             (user.tenant,)).fetchall()
        usage = conn.execute('''SELECT
            (SELECT count(*) FROM users WHERE tenant_id=%s AND active) AS active_users,
            (SELECT count(*) FROM chat_messages WHERE tenant_id=%s AND role='user'
                AND created_at>now()-interval '1 day') AS questions_today,
            (SELECT count(*) FROM guardrail_events WHERE tenant_id=%s
                AND created_at>now()-interval '1 day') AS warnings_today''',
                             (user.tenant, user.tenant, user.tenant)).fetchone()
    return {'documents': docs, 'feedback': votes, 'usage': usage}
