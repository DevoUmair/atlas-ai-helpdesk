"""Sign in, sign out and the current user."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.limits import rate_limit
from app.security import auth
from app.security.auth import Principal, principal

router = APIRouter(prefix='/api/auth')


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


@router.post('/login')
def login(body: Login, request: Request, response: Response):
    address = request.client.host if request.client else 'unknown'
    rate_limit(f'login:{address}:{body.email.lower()}', settings().login_per_minute)
    result = auth.login(body.email, body.password)
    if not result:
        raise HTTPException(401, 'Wrong email or password')
    user, token = result
    response.set_cookie(auth.COOKIE, token, max_age=settings().session_hours * 3600, httponly=True,
                        samesite='strict', secure=settings().cookie_secure)
    return user.public()


@router.post('/logout')
def logout(request: Request, response: Response):
    if token := request.cookies.get(auth.COOKIE):
        auth.logout(token)
    response.delete_cookie(auth.COOKIE)
    return {'signed_out': True}


@router.get('/me')
def me(user: Principal = Depends(principal)):
    return user.public()
