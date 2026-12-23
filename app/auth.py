from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal

from fastapi import Depends, Request, Response
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.config import settings
from app.errors import ApiError

Role = Literal["admin", "teacher"]

_password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")


@dataclass(frozen=True, slots=True)
class AuthUser:
    login: str
    role: Role

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def landing_path(self) -> str:
        return "/admin" if self.is_admin else "/admin/station-codes"


@lru_cache(maxsize=8)
def _prepared_hash(secret_value: str) -> str:
    """Prepare a bcrypt hash from env.

    Env accepts either a ready bcrypt hash (recommended for production) or a
    plaintext password (convenient for initial issuance). The plaintext value
    is hashed once per process, and login verification always goes through
    bcrypt.
    """
    if secret_value.startswith(_BCRYPT_PREFIXES):
        return secret_value
    return _password_context.hash(secret_value)


def verify_password(plain_password: str, prepared_hash: str) -> bool:
    try:
        return _password_context.verify(plain_password, prepared_hash)
    except (ValueError, TypeError):
        return False


def hash_password(plain_password: str) -> str:
    """Utility for generating a bcrypt hash to put into .env."""
    return _password_context.hash(plain_password)


def authenticate(username: str, password: str) -> AuthUser | None:
    candidate = username.strip()
    if not candidate:
        return None

    accounts: tuple[tuple[str, str, Role], ...] = (
        (settings.admin_login, settings.admin_password, "admin"),
        (settings.teacher_login, settings.teacher_password, "teacher"),
    )
    for login, secret_value, role in accounts:
        if not secrets.compare_digest(candidate, login):
            continue
        if verify_password(password, _prepared_hash(secret_value)):
            return AuthUser(login=login, role=role)
        return None
    return None


def create_access_token(user: AuthUser) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.login,
        "role": user.role,
        "iat": int(now.timestamp()),
        "exp": int(
            (now + timedelta(minutes=settings.jwt_ttl_minutes)).timestamp()
        ),
    }
    return jwt.encode(
        payload,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> AuthUser | None:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
    except JWTError:
        return None

    login = payload.get("sub")
    role = payload.get("role")
    if not isinstance(login, str) or role not in ("admin", "teacher"):
        return None

    expected_login = (
        settings.admin_login if role == "admin" else settings.teacher_login
    )
    if not secrets.compare_digest(login, expected_login):
        return None
    return AuthUser(login=login, role=role)


def set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.jwt_cookie_name,
        value=token,
        max_age=settings.jwt_ttl_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.jwt_cookie_name,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def get_optional_user(request: Request) -> AuthUser | None:
    token = request.cookies.get(settings.jwt_cookie_name)
    if not token:
        return None
    return decode_access_token(token)


def require_user(user: AuthUser | None = Depends(get_optional_user)) -> AuthUser:
    if user is None:
        raise ApiError(401, "auth_required", "Требуется авторизация.")
    return user


def require_admin(user: AuthUser = Depends(require_user)) -> AuthUser:
    if not user.is_admin:
        raise ApiError(403, "admin_required", "Доступно только администратору.")
    return user


def require_staff(user: AuthUser = Depends(require_user)) -> AuthUser:
    return user
