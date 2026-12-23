from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """Бизнес-ошибка с единым JSON-форматом для API."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers
        self.extra = extra


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    payload: dict[str, Any] = {
        "status": exc.code,
        "detail": exc.message,
    }
    if exc.extra:
        payload.update(exc.extra)
    return JSONResponse(
        status_code=exc.status_code,
        content=payload,
        headers=exc.headers,
    )
