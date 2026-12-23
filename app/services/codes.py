from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from sqlalchemy import exists, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    Event,
    EventSession,
    Participant,
    Station,
    StationCode,
    Visit,
    utcnow,
)

logger = logging.getLogger(__name__)

# Без I, O, 0 и 1 — их путают при ручном вводе.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

SESSION_CODE_LENGTH = 6
TICKET_CODE_LENGTH = 6
# Полезная нагрузка QR станции. Длиннее шести символов, т.к. это bearer-код,
# который действует 30 минут и даёт доступ к засчитыванию станции.
STATION_CODE_LENGTH = 12

MAX_CODE_GENERATION_ATTEMPTS = 40
TOTAL_STATIONS = 5

# Станции 4 и 5 засчитываются не по QR, а по клику с UTM.
CLICK_EVENT_STATIONS: dict[str, int] = {
    "vk_click": 4,
    "max_click": 5,
}


class CodeServiceError(Exception):
    """Базовая ошибка доменного сервиса кодов."""


class CodeGenerationError(CodeServiceError):
    """Не удалось подобрать свободный код за отведённое число попыток."""


class StationNotFoundError(CodeServiceError):
    pass


class StationUnavailableError(CodeServiceError):
    pass


class InvalidEventKindError(CodeServiceError):
    pass


class RedeemStatus(str, Enum):
    OK = "ok"
    ALREADY_VISITED = "already_visited"
    CODE_EXPIRED = "code_expired"
    CODE_REVOKED = "code_revoked"
    CODE_NOT_FOUND = "code_not_found"
    PARTICIPANT_NOT_FOUND = "participant_not_found"


class ClickStatus(str, Enum):
    OK = "ok"
    ALREADY_VISITED = "already_visited"
    PARTICIPANT_NOT_FOUND = "participant_not_found"


@dataclass(frozen=True, slots=True)
class RedeemResult:
    status: RedeemStatus
    station_id: int | None = None
    station_name: str | None = None


@dataclass(frozen=True, slots=True)
class ClickResult:
    status: ClickStatus
    kind: str
    station_id: int
    station_name: str
    visit_recorded: bool


@dataclass(frozen=True, slots=True)
class StationCodeIssue:
    id: uuid.UUID
    station_id: int
    station_name: str
    code: str
    created_by: str
    created_at: datetime
    expires_at: datetime


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def generate_code(length: int = SESSION_CODE_LENGTH) -> str:
    """Generate a code using cryptographically secure randomness."""
    if length <= 0:
        raise ValueError("Длина кода должна быть положительной.")
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


def normalize_code(value: str) -> str:
    """Normalize a user-entered code for lookup."""
    return value.strip().upper()


def is_valid_code(value: str, length: int | None = None) -> bool:
    if not value:
        return False
    if length is not None and len(value) != length:
        return False
    return all(char in CODE_ALPHABET for char in value)


async def _code_exists(db: AsyncSession, column, candidate: str) -> bool:
    statement = select(exists().where(column == candidate))
    return bool(await db.scalar(statement))


async def generate_unique_code(
    db: AsyncSession,
    column,
    *,
    length: int,
    attempts: int = MAX_CODE_GENERATION_ATTEMPTS,
) -> str:
    """Generate a code that does not exist in ``column`` yet.

    The database UNIQUE constraint remains the final guard against a race
    between two concurrent requests. Callers that create rows can translate an
    IntegrityError into a retry of the whole operation.
    """
    for _ in range(attempts):
        candidate = generate_code(length)
        if not await _code_exists(db, column, candidate):
            return candidate

    logger.error("Failed to generate a unique code after %s attempts", attempts)
    raise CodeGenerationError(
        f"Не удалось сгенерировать уникальный код за {attempts} попыток."
    )


async def generate_unique_session_code(db: AsyncSession) -> str:
    return await generate_unique_code(
        db,
        EventSession.session_code,
        length=SESSION_CODE_LENGTH,
    )


async def generate_unique_ticket_code(db: AsyncSession) -> str:
    return await generate_unique_code(
        db,
        Participant.ticket_code,
        length=TICKET_CODE_LENGTH,
    )


async def generate_unique_station_code(db: AsyncSession) -> str:
    return await generate_unique_code(
        db,
        StationCode.code,
        length=STATION_CODE_LENGTH,
    )


async def _insert_visit_ignoring_conflict(
    db: AsyncSession,
    *,
    participant_id: uuid.UUID,
    station_id: int,
    visited_at: datetime,
) -> bool:
    """Insert a visit with ON CONFLICT DO NOTHING and report if it was new."""
    values = {
        "participant_id": participant_id,
        "station_id": station_id,
        "visited_at": visited_at,
    }

    bind = db.bind
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        statement = pg_insert(Visit).values(**values)
    elif dialect_name == "sqlite":
        statement = sqlite_insert(Visit).values(**values)
    else:
        raise RuntimeError(
            f"Диалект БД {dialect_name!r} не поддерживается для ON CONFLICT."
        )

    statement = (
        statement.on_conflict_do_nothing(
            index_elements=["participant_id", "station_id"]
        ).returning(Visit.station_id)
    )
    result = await db.execute(statement)
    return result.scalar_one_or_none() is not None


async def redeem_station_code(
    db: AsyncSession,
    *,
    station_code: str,
    participant_id: uuid.UUID,
    now: datetime | None = None,
) -> RedeemResult:
    """Redeem a station QR payload for a participant.

    Runs in one transaction. The station code row is locked with
    ``SELECT ... FOR UPDATE`` so a concurrent revoke/expiry check and visit
    insert are serialized. A repeated visit is detected via the
    ``ON CONFLICT DO NOTHING`` result, not via a racy pre-check.

    The caller should pass a fresh session without an already-open transaction.
    """
    current = _ensure_utc(now or utcnow())
    code_value = normalize_code(station_code)

    async with db.begin():
        participant = await db.get(Participant, participant_id)
        if participant is None:
            return RedeemResult(status=RedeemStatus.PARTICIPANT_NOT_FOUND)

        # last_seen_at обновляется при любом запросе участника, включая
        # повторный скан, истёкший/отозванный код и неизвестный код.
        participant.last_seen_at = current

        code_row = await db.scalar(
            select(StationCode)
            .where(StationCode.code == code_value)
            .with_for_update()
        )
        if code_row is None:
            return RedeemResult(status=RedeemStatus.CODE_NOT_FOUND)

        station = await db.get(Station, code_row.station_id)
        station_name = station.name if station is not None else None
        station_info = {
            "station_id": code_row.station_id,
            "station_name": station_name,
        }

        if code_row.revoked_at is not None:
            return RedeemResult(
                status=RedeemStatus.CODE_REVOKED,
                **station_info,
            )

        if _ensure_utc(code_row.expires_at) <= current:
            return RedeemResult(
                status=RedeemStatus.CODE_EXPIRED,
                **station_info,
            )

        inserted = await _insert_visit_ignoring_conflict(
            db,
            participant_id=participant_id,
            station_id=code_row.station_id,
            visited_at=current,
        )
        if not inserted:
            return RedeemResult(
                status=RedeemStatus.ALREADY_VISITED,
                **station_info,
            )

        return RedeemResult(status=RedeemStatus.OK, **station_info)


async def register_click_event(
    db: AsyncSession,
    *,
    participant_id: uuid.UUID,
    kind: str,
    now: datetime | None = None,
) -> ClickResult:
    """Record a VK/MAX click and credit the corresponding click station.

    The event is recorded on every click (analytics), while the visit is
    inserted only once thanks to ON CONFLICT DO NOTHING. The API can therefore
    treat repeated clicks as idempotent for progress purposes.
    """
    current = _ensure_utc(now or utcnow())
    normalized_kind = kind.strip().lower()
    station_id = CLICK_EVENT_STATIONS.get(normalized_kind)
    if station_id is None:
        raise InvalidEventKindError(
            "Допустимые kind: " + ", ".join(sorted(CLICK_EVENT_STATIONS))
        )

    async with db.begin():
        station = await db.get(Station, station_id)
        if (
            station is None
            or not station.is_active
            or station.kind != "click"
        ):
            raise StationUnavailableError(
                f"Станция {station_id} недоступна для кликового засчитывания."
            )

        participant = await db.get(Participant, participant_id)
        if participant is None:
            return ClickResult(
                status=ClickStatus.PARTICIPANT_NOT_FOUND,
                kind=normalized_kind,
                station_id=station_id,
                station_name=station.name,
                visit_recorded=False,
            )

        participant.last_seen_at = current

        await db.execute(
            insert(Event).values(
                id=uuid.uuid4(),
                participant_id=participant_id,
                kind=normalized_kind,
                ts=current,
            )
        )

        inserted = await _insert_visit_ignoring_conflict(
            db,
            participant_id=participant_id,
            station_id=station_id,
            visited_at=current,
        )

        return ClickResult(
            status=(
                ClickStatus.OK if inserted else ClickStatus.ALREADY_VISITED
            ),
            kind=normalized_kind,
            station_id=station_id,
            station_name=station.name,
            visit_recorded=inserted,
        )


async def create_station_code(
    db: AsyncSession,
    *,
    station_id: int,
    created_by: str,
    ttl_minutes: int | None = None,
    now: datetime | None = None,
) -> StationCodeIssue:
    """Issue a QR station code with the configured 30-minute TTL.

    Only active QR stations are allowed: click stations 4/5 are credited by
    POST /api/event, not by scanning a code. A SAVEPOINT absorbs the extremely
    rare race where two requests generate the same unique code.
    """
    current = _ensure_utc(now or utcnow())
    ttl = (
        settings.station_code_ttl_minutes
        if ttl_minutes is None
        else ttl_minutes
    )
    if ttl <= 0:
        raise ValueError("TTL кода станции должен быть положительным.")

    creator = created_by.strip()
    if not creator:
        raise ValueError("created_by не может быть пустым.")

    expires_at = current + timedelta(minutes=ttl)

    # Сессия должна быть чистой (без уже открытой транзакции).
    async with db.begin():
        station = await db.get(Station, station_id)
        if station is None:
            raise StationNotFoundError(f"Станция {station_id} не найдена.")
        if not station.is_active or station.kind != "qr":
            raise StationUnavailableError(
                f"Станция {station_id} недоступна для выдачи QR-кода."
            )

        for _ in range(MAX_CODE_GENERATION_ATTEMPTS):
            candidate = generate_code(STATION_CODE_LENGTH)
            if await _code_exists(db, StationCode.code, candidate):
                continue

            new_id = uuid.uuid4()
            try:
                async with db.begin_nested():
                    await db.execute(
                        insert(StationCode).values(
                            id=new_id,
                            station_id=station_id,
                            code=candidate,
                            created_by=creator,
                            created_at=current,
                            expires_at=expires_at,
                            revoked_at=None,
                        )
                    )
            except IntegrityError:
                # Другой запрос успел вставить тот же код — пробуем ещё раз.
                logger.debug("Station code collision, retrying generation")
                continue

            return StationCodeIssue(
                id=new_id,
                station_id=station_id,
                station_name=station.name,
                code=candidate,
                created_by=creator,
                created_at=current,
                expires_at=expires_at,
            )

    logger.error(
        "Failed to issue a unique station code after %s attempts",
        MAX_CODE_GENERATION_ATTEMPTS,
    )
    raise CodeGenerationError(
        "Не удалось сгенерировать уникальный код станции."
    )
