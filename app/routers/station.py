from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.dependencies import get_participant_id
from app.errors import ApiError
from app.models import EventSession, Station, StationCode, utcnow
from app.schemas import RedeemRequest, RedeemResponse
from app.services.codes import (
    STATION_CODE_LENGTH,
    RedeemStatus,
    is_valid_code,
    normalize_code,
    redeem_station_code,
)
from app.templating import templates

router = APIRouter(tags=["station"])

# HTTP-статусы и сообщения для ожидаемых бизнес-исходов погашения кода.
_REJECTIONS: dict[RedeemStatus, tuple[int, str]] = {
    RedeemStatus.ALREADY_VISITED: (409, "Станция уже засчитана."),
    RedeemStatus.CODE_EXPIRED: (
        410,
        "Срок действия кода истёк. Попросите преподавателя обновить QR.",
    ),
    RedeemStatus.CODE_REVOKED: (403, "Код отозван преподавателем."),
    RedeemStatus.CODE_NOT_FOUND: (404, "Код станции не найден."),
    RedeemStatus.PARTICIPANT_NOT_FOUND: (
        404,
        "Участник не найден. Начните маршрут заново или восстановите код.",
    ),
}

_PAGE_ERRORS: dict[str, tuple[int, str, str]] = {
    "code_not_found": (
        404,
        "Код не найден",
        "Проверьте QR-код или попросите преподавателя показать новый.",
    ),
    "code_revoked": (
        403,
        "Код отозван",
        "Преподаватель отозвал этот код. Попросите показать новый QR.",
    ),
    "code_expired": (
        410,
        "Срок действия кода истёк",
        "Код действует 30 минут. Попросите преподавателя обновить QR.",
    ),
}


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@router.post(
    "/api/code/redeem",
    response_model=RedeemResponse,
)
async def redeem(
    payload: RedeemRequest,
    participant_id: UUID = Depends(get_participant_id),
    db: AsyncSession = Depends(get_db),
) -> RedeemResponse:
    result = await redeem_station_code(
        db,
        station_code=payload.station_code,
        participant_id=participant_id,
    )

    if result.status == RedeemStatus.OK:
        if result.station_id is None:
            raise ApiError(500, "station_unavailable", "Станция не найдена.")
        return RedeemResponse(
            status=RedeemStatus.OK.value,
            station_id=result.station_id,
            station_name=result.station_name,
        )

    rejection = _REJECTIONS.get(result.status)
    if rejection is None:
        raise ApiError(500, "redeem_failed", "Не удалось засчитать станцию.")

    status_code, message = rejection
    extra = {
        "station_id": result.station_id,
        "station_name": result.station_name,
    }
    raise ApiError(
        status_code,
        result.status.value,
        message,
        extra=extra,
    )


@router.get(
    "/s/{station_code}",
    response_class=HTMLResponse,
    name="station_redeem",
)
async def station_redeem_page(
    request: Request,
    station_code: str,
    session_code: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """QR landing page: validate TTL, then the browser binds localStorage.

    The page itself does not create a participant. The inline frontend script
    calls /api/participant/init only if no participant_id is stored, then
    calls /api/code/redeem and redirects to /route with a flash message.
    """
    current = utcnow()
    normalized_code = normalize_code(station_code)
    normalized_query_session = (
        normalize_code(session_code) if session_code else ""
    )

    station_name: str | None = None
    expires_at: str | None = None
    error_code: str | None = None

    if not is_valid_code(normalized_code, STATION_CODE_LENGTH):
        error_code = "code_not_found"
    else:
        row = (
            await db.execute(
                select(StationCode, Station.name)
                .join(Station, Station.id == StationCode.station_id)
                .where(StationCode.code == normalized_code)
            )
        ).first()

        if row is None:
            error_code = "code_not_found"
        else:
            code_row, station_name = row
            if code_row.revoked_at is not None:
                error_code = "code_revoked"
            elif _ensure_utc(code_row.expires_at) <= current:
                error_code = "code_expired"
            else:
                expires_at = _ensure_utc(code_row.expires_at).isoformat()

    # If the code is valid, pass at most one active session code as a fallback
    # for the "no participant in localStorage" case. With several overlapping
    # sessions the page asks for the session code instead of guessing.
    active_session_code = ""
    if error_code is None:
        active_codes = list(
            (
                await db.execute(
                    select(EventSession.session_code)
                    .where(
                        EventSession.starts_at <= current,
                        EventSession.ends_at >= current,
                    )
                    .order_by(EventSession.starts_at.desc())
                    .limit(2)
                )
            ).scalars().all()
        )
        if len(active_codes) == 1:
            active_session_code = active_codes[0]

    context: dict[str, object] = {
        "station_code": normalized_code,
        "station_name": station_name or "Станция",
        "expires_at": expires_at or "",
        "session_code": (
            normalized_query_session
            if is_valid_code(normalized_query_session, 6)
            else ""
        ),
        "active_session_code": active_session_code,
        "error_code": error_code,
        "error_title": "",
        "error_message": "",
        "total_stations": 5,
    }

    status_code = 200
    if error_code is not None:
        status_code, error_title, error_message = _PAGE_ERRORS[error_code]
        context["error_title"] = error_title
        context["error_message"] = error_message

    return templates.TemplateResponse(
        request=request,
        name="station_redeem.html",
        context=context,
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )
