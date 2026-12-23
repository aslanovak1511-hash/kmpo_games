from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.dependencies import get_participant_id
from app.errors import ApiError
from app.schemas import (
    EventRequest,
    EventResponse,
    ParticipantInitRequest,
    ParticipantProgressResponse,
    ParticipantRestoreRequest,
)
from app.services.codes import (
    ClickStatus,
    InvalidEventKindError,
    StationUnavailableError,
    register_click_event,
)
from app.services.participants import (
    InitStatus,
    create_participant,
    get_participant_progress,
    restore_participant,
)
from app.services.rate_limit import SlidingWindowRateLimiter

router = APIRouter(tags=["participant"])

restore_rate_limiter = SlidingWindowRateLimiter(
    limit=settings.restore_rate_limit_per_minute,
    window_seconds=60.0,
)


def _client_ip(request: Request) -> str:
    if request.client is None or not request.client.host:
        return "unknown"
    return request.client.host


@router.post(
    "/api/participant/init",
    response_model=ParticipantProgressResponse,
)
async def init_participant(
    payload: ParticipantInitRequest,
    db: AsyncSession = Depends(get_db),
) -> ParticipantProgressResponse:
    """Create a participant only on an explicit "Начать маршрут" click."""
    result = await create_participant(db, session_code=payload.session_code)

    if result.status == InitStatus.SESSION_NOT_FOUND:
        raise ApiError(404, "session_not_found", "Сессия мероприятия не найдена.")
    if result.status == InitStatus.SESSION_NOT_ACTIVE:
        raise ApiError(
            409,
            "session_not_active",
            "Сессия мероприятия сейчас не активна.",
        )
    if result.progress is None:
        raise ApiError(500, "progress_unavailable", "Не удалось получить прогресс.")

    return ParticipantProgressResponse.model_validate(result.progress)


@router.post(
    "/api/participant/restore",
    response_model=ParticipantProgressResponse,
)
async def restore(
    payload: ParticipantRestoreRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ParticipantProgressResponse:
    """Restore progress by ticket_code; limited to 10 attempts/min/IP."""
    decision = restore_rate_limiter.hit(_client_ip(request))
    if not decision.allowed:
        raise ApiError(
            429,
            "rate_limited",
            "Слишком много попыток восстановления. Попробуйте позже.",
            headers={"Retry-After": str(decision.retry_after)},
        )

    progress = await restore_participant(db, ticket_code=payload.ticket_code)
    if progress is None:
        raise ApiError(
            404,
            "ticket_not_found",
            "Участник с таким кодом не найден.",
        )

    return ParticipantProgressResponse.model_validate(progress)


@router.get(
    "/api/participant/me",
    response_model=ParticipantProgressResponse,
)
async def me(
    participant_id: UUID = Depends(get_participant_id),
    db: AsyncSession = Depends(get_db),
) -> ParticipantProgressResponse:
    progress = await get_participant_progress(db, participant_id)
    if progress is None:
        raise ApiError(404, "participant_not_found", "Участник не найден.")
    return ParticipantProgressResponse.model_validate(progress)


@router.post(
    "/api/event",
    response_model=EventResponse,
)
async def event(
    payload: EventRequest,
    participant_id: UUID = Depends(get_participant_id),
    db: AsyncSession = Depends(get_db),
) -> EventResponse:
    """Record a VK/MAX click and credit station 4/5 once."""
    try:
        result = await register_click_event(
            db,
            participant_id=participant_id,
            kind=payload.kind,
        )
    except InvalidEventKindError as exc:
        raise ApiError(400, "invalid_event_kind", str(exc)) from exc
    except StationUnavailableError as exc:
        raise ApiError(503, "station_unavailable", str(exc)) from exc

    if result.status == ClickStatus.PARTICIPANT_NOT_FOUND:
        raise ApiError(404, "participant_not_found", "Участник не найден.")

    return EventResponse(
        status=result.status.value,
        kind=result.kind,
        station_id=result.station_id,
        station_name=result.station_name,
        visit_recorded=result.visit_recorded,
    )
