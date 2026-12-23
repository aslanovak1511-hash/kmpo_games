from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from app.auth import (
    AuthUser,
    authenticate,
    clear_auth_cookie,
    create_access_token,
    require_user,
    set_auth_cookie,
)
from app.errors import ApiError
from app.schemas import RequestModel
from app.services.rate_limit import SlidingWindowRateLimiter

router = APIRouter(tags=["auth"])

login_rate_limiter = SlidingWindowRateLimiter(limit=20, window_seconds=60.0)


class LoginRequest(RequestModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class UserResponse(RequestModel):
    login: str
    role: str
    landing: str


@router.post("/api/admin/login", response_model=UserResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
) -> UserResponse:
    client_ip = request.client.host if request.client else "unknown"
    decision = login_rate_limiter.hit(client_ip)
    if not decision.allowed:
        raise ApiError(
            429,
            "rate_limited",
            "Слишком много попыток входа. Попробуйте позже.",
            headers={"Retry-After": str(decision.retry_after)},
        )

    user = authenticate(payload.username, payload.password)
    if user is None:
        raise ApiError(401, "invalid_credentials", "Неверный логин или пароль.")

    set_auth_cookie(response, create_access_token(user))
    return UserResponse(
        login=user.login,
        role=user.role,
        landing=user.landing_path,
    )


@router.post("/api/admin/logout")
async def logout(response: Response) -> dict[str, str]:
    clear_auth_cookie(response)
    return {"status": "ok"}


@router.get("/api/admin/me", response_model=UserResponse)
async def me(user: AuthUser = Depends(require_user)) -> UserResponse:
    return UserResponse(
        login=user.login,
        role=user.role,
        landing=user.landing_path,
    )
