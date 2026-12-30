"""Sign-up and the admin's user management (create, read, update, delete)."""
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.security.auth import DEPARTMENTS, ROLES, Principal, require
from app.core.config import settings
from app.core.db import audit, connection
from app.core.limits import rate_limit
from app.security.passwords import MIN_LENGTH, generate_password, hash_password

admin = require('admin')
router = APIRouter()
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
COLUMNS = 'id,name,email,department,roles,active,pending,created_at'


class Person(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(max_length=200)
    password: str = Field(min_length=MIN_LENGTH, max_length=200)
    department: str

    @field_validator('email')
    @classmethod
    def valid_email(cls, value):
        value = value.strip().lower()
        if not EMAIL.match(value):
            raise ValueError('Enter a valid email address')
        return value

    @field_validator('department')
    @classmethod
    def known_department(cls, value):
        if value not in DEPARTMENTS:
            raise ValueError(f"Department must be one of: {', '.join(DEPARTMENTS)}")
        return value


class NewUser(Person):
    password: str | None = Field(default=None, min_length=MIN_LENGTH, max_length=200)  # empty: generate one
    role: str = 'employee'


class Change(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    department: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=MIN_LENGTH, max_length=200)
    reset_password: bool = False  # generate a new one and return it once


def _insert(conn, person: Person, role: str, active: bool):
    """Return the new id, or None if the email is taken."""
    row = conn.execute('''INSERT INTO users(tenant_id,email,name,password_hash,department,roles,active,pending)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING RETURNING id''',
                       (settings().tenant_id, person.email, person.name.strip(), hash_password(person.password),
                        person.department, [role], active, not active)).fetchone()
    if not row:
        return None
    for leave_type, total in (('annual', 21), ('sick', 10)):
        for offset in (0, 1):
            conn.execute('''INSERT INTO leave_balances(user_id,year,leave_type,total_days)
                            VALUES (%s,extract(year FROM now())::int+%s,%s,%s) ON CONFLICT DO NOTHING''',
                         (row['id'], offset, leave_type, total))
    return str(row['id'])


@router.post('/api/auth/signup')
def signup(body: Person, request: Request):
    if not settings().signup_enabled:
        raise HTTPException(403, 'Sign-up is turned off. Ask the administrator for an account.')
    rate_limit(f"signup:{request.client.host if request.client else 'unknown'}", 5, 300)
    with connection() as conn:
        _insert(conn, body, 'employee', active=False)
    # Same reply whether or not the email exists, so accounts cannot be discovered.
    return {'message': 'Request received. You can sign in after the administrator approves your account.'}


@router.get('/api/admin/users')
def list_users(user: Principal = Depends(admin)):
    with connection() as conn:
        rows = conn.execute(f'SELECT {COLUMNS} FROM users WHERE tenant_id=%s ORDER BY pending DESC, name LIMIT 500',
                            (user.tenant,)).fetchall()
    return {'users': rows, 'departments': DEPARTMENTS, 'roles': ROLES}


@router.post('/api/admin/users')
def create_user(body: NewUser, user: Principal = Depends(admin)):
    if body.role not in ROLES:
        raise HTTPException(400, 'Unknown role')
    generated = None if body.password else generate_password()
    if generated:
        body.password = generated
    with connection() as conn:
        new_id = _insert(conn, body, body.role, active=True)
        if not new_id:
            raise HTTPException(409, 'That email is already registered')
        audit(conn, user.subject, user.tenant, 'user_created', {'user_id': new_id, 'role': body.role})
    # Shown to the admin once. Only the hash is stored.
    return {'id': new_id, 'password': generated}


@router.patch('/api/admin/users/{user_id}')
def update_user(user_id: uuid.UUID, body: Change, user: Principal = Depends(admin)):
    if body.department is not None and body.department not in DEPARTMENTS:
        raise HTTPException(400, 'Unknown department')
    if body.role is not None and body.role not in ROLES:
        raise HTTPException(400, 'Unknown role')
    # Never let the admin lock themselves out.
    if str(user_id) == user.subject and (body.active is False or body.role not in (None, 'admin')):
        raise HTTPException(409, 'You cannot disable or demote your own account')
    generated = generate_password() if body.reset_password else None
    password = generated or body.password
    changes = {'name': body.name, 'department': body.department, 'active': body.active,
               'roles': [body.role] if body.role else None,
               'password_hash': hash_password(password) if password else None,
               'pending': False if body.active is not None else None}
    changes = {column: value for column, value in changes.items() if value is not None}
    if not changes:
        return {'updated': False}
    assignments = ','.join(f'{column}=%s' for column in changes)  # column names are fixed above
    with connection() as conn:
        row = conn.execute(f'UPDATE users SET {assignments} WHERE id=%s AND tenant_id=%s RETURNING id',
                           (*changes.values(), user_id, user.tenant)).fetchone()
        if not row:
            raise HTTPException(404, 'User not found')
        if password or body.active is False or body.role:
            conn.execute('DELETE FROM sessions WHERE user_id=%s', (user_id,))
        audit(conn, user.subject, user.tenant, 'user_updated',
              {'user_id': str(user_id), 'fields': [c for c in changes if c != 'password_hash']})
    return {'updated': True, 'password': generated}


@router.delete('/api/admin/users/{user_id}')
def delete_user(user_id: uuid.UUID, user: Principal = Depends(admin)):
    if str(user_id) == user.subject:
        raise HTTPException(409, 'You cannot delete your own account')
    with connection() as conn:
        row = conn.execute('DELETE FROM users WHERE id=%s AND tenant_id=%s RETURNING email',
                           (user_id, user.tenant)).fetchone()
        if not row:
            raise HTTPException(404, 'User not found')
        # Their chats and unfinished requests go with them. Audit and guardrail records stay.
        conn.execute('''DELETE FROM chat_messages WHERE conversation_id IN
                        (SELECT id FROM conversations WHERE user_id=%s)''', (str(user_id),))
        conn.execute('DELETE FROM conversations WHERE user_id=%s', (str(user_id),))
        conn.execute('DELETE FROM pending_actions WHERE user_id=%s', (str(user_id),))
        audit(conn, user.subject, user.tenant, 'user_deleted', {'user_id': str(user_id)})
    return {'deleted': True}
