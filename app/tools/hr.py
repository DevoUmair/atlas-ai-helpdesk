"""Leave tools. Every query is limited to the signed-in user (the admin decides leave requests)."""
from datetime import date, timedelta

from fastapi import HTTPException

from app.security.auth import Principal
from app.core.db import audit, connection

NOTICE_DAYS = 14  # handbook: 3 or more days need 2 weeks' notice


def working_days(start: date, end: date) -> int:
    return sum((start + timedelta(n)).weekday() < 5 for n in range((end - start).days + 1))


def check_dates(start: date, end: date, leave_type: str, today: date) -> int:
    if leave_type not in ('annual', 'sick'):
        raise ValueError('Leave type must be annual or sick.')
    if end < start:
        raise ValueError('The end date is before the start date.')
    if start.year != end.year:
        raise ValueError('Please make a separate request for each calendar year.')
    days = working_days(start, end)
    if days == 0:
        raise ValueError('Those dates contain no working days.')
    if leave_type == 'annual':
        if start < today:
            raise ValueError('Annual leave cannot start in the past.')
        if days >= 3 and (start - today).days < NOTICE_DAYS:
            raise ValueError('Leave of 3 days or more must be requested at least 2 weeks in advance.')
    return days


def get_my_leave_balance(user: Principal) -> list[dict]:
    with connection() as conn:
        rows = conn.execute('''SELECT b.year,b.leave_type,b.total_days,b.used_days,
                 COALESCE((SELECT sum(r.days) FROM leave_requests r WHERE r.user_id=b.user_id AND r.status='pending'
                           AND r.leave_type=b.leave_type AND extract(year FROM r.start_date)=b.year),0) AS pending_days
               FROM leave_balances b WHERE b.user_id=%s AND b.year>=%s ORDER BY b.year,b.leave_type''',
                            (user.subject, date.today().year)).fetchall()
    return [{**r, 'pending_days': int(r['pending_days']),
             'remaining_days': r['total_days'] - r['used_days'] - int(r['pending_days'])} for r in rows]


def request_leave(user: Principal, start: date, end: date, leave_type: str, idempotency_key: str) -> dict:
    with connection() as conn:
        existing = conn.execute('SELECT id,days,status FROM leave_requests WHERE user_id=%s AND idempotency_key=%s',
                                (user.subject, idempotency_key)).fetchone()
        if existing:
            return {**existing, 'id': str(existing['id'])}
        days = check_dates(start, end, leave_type, date.today())
        # Locking the balance row serialises concurrent requests from the same person.
        balance = conn.execute('''SELECT total_days,used_days FROM leave_balances
                                  WHERE user_id=%s AND year=%s AND leave_type=%s FOR UPDATE''',
                               (user.subject, start.year, leave_type)).fetchone()
        if not balance:
            raise ValueError(f'No {leave_type} leave balance is set up for {start.year}.')
        overlap = conn.execute('''SELECT 1 FROM leave_requests WHERE user_id=%s AND status<>'rejected'
                                  AND start_date<=%s AND end_date>=%s''', (user.subject, end, start)).fetchone()
        if overlap:
            raise ValueError('You already have a leave request covering some of those dates.')
        pending = conn.execute('''SELECT COALESCE(sum(days),0) AS total FROM leave_requests WHERE user_id=%s
                                  AND status='pending' AND leave_type=%s AND extract(year FROM start_date)=%s''',
                               (user.subject, leave_type, start.year)).fetchone()['total']
        remaining = balance['total_days'] - balance['used_days'] - int(pending)
        if days > remaining:
            raise ValueError(f'You asked for {days} days but only {remaining} are available.')
        row = conn.execute('''INSERT INTO leave_requests(tenant_id,user_id,leave_type,start_date,end_date,days,idempotency_key)
                              VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id,days,status''',
                           (user.tenant, user.subject, leave_type, start, end, days, idempotency_key)).fetchone()
        audit(conn, user.subject, user.tenant, 'tool_request_leave', {'id': str(row['id']), 'days': days})
    return {**row, 'id': str(row['id'])}


def my_requests(user: Principal) -> list[dict]:
    with connection() as conn:
        return conn.execute('''SELECT id,leave_type,start_date,end_date,days,status FROM leave_requests
                               WHERE user_id=%s ORDER BY created_at DESC LIMIT 50''', (user.subject,)).fetchall()


def pending_requests(admin: Principal) -> list[dict]:
    with connection() as conn:
        return conn.execute('''SELECT r.id,u.name AS requester,r.leave_type,r.start_date,r.end_date,r.days
            FROM leave_requests r JOIN users u ON u.id=r.user_id
            WHERE r.tenant_id=%s AND r.status='pending' AND r.user_id<>%s ORDER BY r.created_at LIMIT 100''',
                            (admin.tenant, admin.subject)).fetchall()


def decide_leave(admin: Principal, request_id, approve: bool) -> str:
    """Admin only, never their own request, and only once."""
    if not admin.admin:
        raise HTTPException(403, 'Only the admin can approve leave')
    status = 'approved' if approve else 'rejected'
    with connection() as conn:
        row = conn.execute('''UPDATE leave_requests SET status=%s,decided_by=%s,decided_at=now()
            WHERE id=%s AND status='pending' AND tenant_id=%s AND user_id<>%s
            RETURNING user_id,leave_type,days,start_date''',
                           (status, admin.subject, request_id, admin.tenant, admin.subject)).fetchone()
        if not row:
            raise HTTPException(404, 'No pending request with that ID')
        if approve:
            conn.execute('''UPDATE leave_balances SET used_days=used_days+%s
                            WHERE user_id=%s AND year=%s AND leave_type=%s''',
                         (row['days'], row['user_id'], row['start_date'].year, row['leave_type']))
        audit(conn, admin.subject, admin.tenant, 'leave_decided', {'id': str(request_id), 'status': status})
    return status
