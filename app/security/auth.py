"""Login sessions, roles and document audiences.

Identity always comes from the session cookie. Nothing sent by the browser or
written by a model can choose who the user is.
"""
import hashlib
import secrets
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from app.core.config import settings
from app.core.db import audit, connection
from app.security.passwords import hash_password, verify_password

COOKIE = 'atlas_session'
ROLES = ('employee', 'admin')
DEPARTMENTS = ('HR', 'IT', 'Finance')
AUDIENCES = ('all-staff', 'hr', 'it', 'finance')
_DUMMY_HASH = hash_password('no-such-user-password')


@dataclass(frozen=True)
class Principal:
    subject: str
    email: str
    name: str
    tenant: str
    department: str
    roles: tuple[str, ...]

    def has(self, *roles) -> bool:
        return any(role in self.roles for role in roles)

    @property
    def admin(self) -> bool:
        return 'admin' in self.roles

    @property
    def groups(self) -> tuple[str, ...]:
        """Document audiences this user can read. The admin manages every document."""
        return AUDIENCES if self.admin else ('all-staff', self.department.lower())

    def public(self) -> dict:
        return {'name': self.name, 'email': self.email, 'department': self.department, 'admin': self.admin}


def _principal(row) -> Principal:
    return Principal(subject=str(row['id']), email=row['email'], name=row['name'],
                     tenant=row['tenant_id'], department=row['department'], roles=tuple(row['roles']))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(email: str, password: str):
    """Return (principal, session token), or None for a wrong email or password."""
    with connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE lower(email)=lower(%s) AND active', (email,)).fetchone()
        # Always hash, so timing does not reveal whether the email exists.
        valid = verify_password(password, row['password_hash'] if row else _DUMMY_HASH)
        if not row or not valid:
            return None
        token = secrets.token_urlsafe(32)
        conn.execute('DELETE FROM sessions WHERE expires_at<now()')
        conn.execute('INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (%s,%s,now()+make_interval(hours=>%s))',
                     (_token_hash(token), row['id'], settings().session_hours))
        audit(conn, str(row['id']), row['tenant_id'], 'login', {})
    return _principal(row), token


def logout(token: str):
    with connection() as conn:
        conn.execute('DELETE FROM sessions WHERE token_hash=%s', (_token_hash(token),))


def principal_for_token(token: str) -> Principal | None:
    # Roles are read on every request, so changes apply immediately.
    with connection() as conn:
        row = conn.execute('''SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id
                              WHERE s.token_hash=%s AND s.expires_at>now() AND u.active''',
                           (_token_hash(token),)).fetchone()
    return _principal(row) if row else None


def principal(request: Request) -> Principal:
    token = request.cookies.get(COOKIE)
    user = principal_for_token(token) if token else None
    if not user:
        raise HTTPException(401, 'Please sign in')
    return user


def require(*roles):
    def dependency(user: Principal = Depends(principal)) -> Principal:
        if not user.has(*roles):
            raise HTTPException(403, 'Your role does not allow this action')
        return user
    return dependency
