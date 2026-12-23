from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EventSession, Participant, Visit, utcnow
from app.services.codes import (
    MAX_CODE_GENERATION_ATTEMPTS,
    SESSION_CODE_LENGTH,
    TICKET_CODE_LENGTH,
    CodeGenerationError,
    generate_unique_ticket_code,
    is_valid_code,
    normalize_code,
)

logger = logging.getLogger(__name__)

TOTAL_STATIONS = 5


class InitStatus(str, Enum):
    OK = "ok"
    SESSION_NOT_FOUND = "session_not_found"
    SESSION_NOT_ACTIVE = "session_not_active"


@dataclass(frozen=True, slots=True)
class ParticipantProgress:
    participant_id: uuid.UUID
    ticket_code: str
    visited: list[int]
    total: int
    all_done: bool


@dataclass(frozen=True, slots=True)
class InitResult:
    status: InitStatus
    progress: ParticipantProgress | None = None


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _load_progress(
    db: AsyncSession,
    participant: Participant,
) -> ParticipantProgress:
    result = await db.execute(
        select(Visit.station_id)
        .where(Visit.participant_id == participant.id)
        .order_by(Visit.station_id)
    )
    visited = [int(station_id) for station_id in result.scalars().all()]
    return ParticipantProgress(
        participant_id=participant.id,
        ticket_code=participant.ticket_code,
        visited=visited,
        total=TOTAL_STATIONS,
        all_done=len(visited) >= TOTAL_STATIONS,
    )


async def create_participant(
    db: AsyncSession,
    *,
    session_code: str,
    now: datetime | None = None,
) -> InitResult:
    """Lazily create a participant for an active event session.

    The participant is created only when this function is called (the client
    calls it from the "Начать маршрут" button). A ticket code collision is
    absorbed by a SAVEPOINT and retried.
    """
    current = _ensure_utc(now or utcnow())
    normalized_session_code = normalize_code(session_code)
    if not is_valid_code(normalized_session_code, SESSION_CODE_LENGTH):
        return InitResult(status=InitStatus.SESSION_NOT_FOUND)

    async with db.begin():
        session = await db.scalar(
            select(EventSession).where(
                EventSession.session_code == normalized_session_code
            )
        )
        if session is None:
            return InitResult(status=InitStatus.SESSION_NOT_FOUND)

        starts_at = _ensure_utc(session.starts_at)
        ends_at = _ensure_utc(session.ends_at)
        if not starts_at <= current <= ends_at:
            return InitResult(status=InitStatus.SESSION_NOT_ACTIVE)

        for _ in range(MAX_CODE_GENERATION_ATTEMPTS):
            ticket_code = await generate_unique_ticket_code(db)
            participant_id = uuid.uuid4()
            try:
                async with db.begin_nested():
                    await db.execute(
                        insert(Participant).values(
                            id=participant_id,
                            session_id=session.id,
                            ticket_code=ticket_code,
                            created_at=current,
                            last_seen_at=current,
                            reset_at=None,
                            archived_at=None,
                        )
                    )
            except IntegrityError:
                logger.debug("Ticket code collision, retrying participant creation")
                continue

            return InitResult(
                status=InitStatus.OK,
                progress=ParticipantProgress(
                    participant_id=participant_id,
                    ticket_code=ticket_code,
                    visited=[],
                    total=TOTAL_STATIONS,
                    all_done=False,
                ),
            )

        logger.error(
            "Failed to create participant with a unique ticket after %s attempts",
            MAX_CODE_GENERATION_ATTEMPTS,
        )
        raise CodeGenerationError(
            "Не удалось сгенерировать уникальный код участника."
        )


async def restore_participant(
    db: AsyncSession,
    *,
    ticket_code: str,
    now: datetime | None = None,
) -> ParticipantProgress | None:
    """Restore progress on another device and update last_seen_at."""
    current = _ensure_utc(now or utcnow())
    normalized_ticket = normalize_code(ticket_code)
    if not is_valid_code(normalized_ticket, TICKET_CODE_LENGTH):
        return None

    async with db.begin():
        participant = await db.scalar(
            select(Participant).where(
                Participant.ticket_code == normalized_ticket
            )
        )
        if participant is None:
            return None

        participant.last_seen_at = current
        return await _load_progress(db, participant)


async def get_participant_progress(
    db: AsyncSession,
    participant_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> ParticipantProgress | None:
    """Return progress and update last_seen_at for a participant request."""
    current = _ensure_utc(now or utcnow())

    async with db.begin():
        participant = await db.get(Participant, participant_id)
        if participant is None:
            return None

        participant.last_seen_at = current
        return await _load_progress(db, participant)
