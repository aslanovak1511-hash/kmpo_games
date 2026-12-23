from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    EventSession,
    Participant,
    Program,
    StationCode,
    Visit,
    utcnow,
)
from app.services.codes import (
    SESSION_CODE_LENGTH,
    generate_unique_session_code,
    is_valid_code,
    normalize_code,
)
from app.timeutils import ensure_utc, localize_input


class AdminOpsError(Exception):
    """Base error for administrative operations."""


class SessionNotFoundError(AdminOpsError):
    pass


class SessionCodeConflictError(AdminOpsError):
    pass


class SessionHasAllDoneError(AdminOpsError):
    pass


class InvalidSessionCodeError(AdminOpsError):
    pass


class ProgramNotFoundError(AdminOpsError):
    pass


class ProgramConflictError(AdminOpsError):
    pass


class ParticipantNotFoundError(AdminOpsError):
    pass


class ParticipantNotArchivedError(AdminOpsError):
    pass


class StationCodeNotFoundError(AdminOpsError):
    pass


class StationCodeAccessDeniedError(AdminOpsError):
    pass


def _visit_count_expression():
    return (
        select(func.count(Visit.station_id))
        .select_from(Visit)
        .where(Visit.participant_id == Participant.id)
        .correlate(Participant)
        .scalar_subquery()
    )


async def create_event_session(
    db: AsyncSession,
    *,
    event_date: date,
    starts_at: datetime,
    ends_at: datetime,
    session_code: str | None = None,
) -> EventSession:
    normalized_start = localize_input(starts_at)
    normalized_end = localize_input(ends_at)
    if normalized_end <= normalized_start:
        raise ValueError("Окончание сессии должно быть позже начала.")

    normalized_code: str | None = None
    if session_code:
        normalized_code = normalize_code(session_code)
        if not is_valid_code(normalized_code, SESSION_CODE_LENGTH):
            raise InvalidSessionCodeError(
                "Код сессии должен состоять из 6 символов алфавита "
                "ABCDEFGHJKLMNPQRSTUVWXYZ23456789."
            )

    try:
        async with db.begin():
            if normalized_code is not None:
                exists = await db.scalar(
                    select(EventSession.id).where(
                        EventSession.session_code == normalized_code
                    )
                )
                if exists is not None:
                    raise SessionCodeConflictError(
                        "Сессия с таким кодом уже существует."
                    )
                code = normalized_code
            else:
                code = await generate_unique_session_code(db)

            session = EventSession(
                id=uuid.uuid4(),
                event_date=event_date,
                session_code=code,
                starts_at=normalized_start,
                ends_at=normalized_end,
                created_at=utcnow(),
            )
            db.add(session)
            await db.flush()
            return session
    except IntegrityError as exc:
        raise SessionCodeConflictError(
            "Сессия с таким кодом уже существует."
        ) from exc


async def update_event_session(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    changes: dict[str, Any],
) -> EventSession:
    try:
        async with db.begin():
            session = await db.get(EventSession, session_id)
            if session is None:
                raise SessionNotFoundError("Сессия не найдена.")

            if "session_code" in changes and changes["session_code"] is not None:
                normalized = normalize_code(changes["session_code"])
                if not is_valid_code(normalized, SESSION_CODE_LENGTH):
                    raise InvalidSessionCodeError(
                        "Код сессии должен состоять из 6 допустимых символов."
                    )
                duplicate = await db.scalar(
                    select(EventSession.id).where(
                        EventSession.session_code == normalized,
                        EventSession.id != session_id,
                    )
                )
                if duplicate is not None:
                    raise SessionCodeConflictError(
                        "Сессия с таким кодом уже существует."
                    )
                session.session_code = normalized

            if "event_date" in changes and changes["event_date"] is not None:
                session.event_date = changes["event_date"]

            if "starts_at" in changes and changes["starts_at"] is not None:
                session.starts_at = localize_input(changes["starts_at"])
            if "ends_at" in changes and changes["ends_at"] is not None:
                session.ends_at = localize_input(changes["ends_at"])

            if ensure_utc(session.ends_at) <= ensure_utc(session.starts_at):
                raise ValueError("Окончание сессии должно быть позже начала.")

            await db.flush()
            return session
    except IntegrityError as exc:
        raise SessionCodeConflictError(
            "Сессия с таким кодом уже существует."
        ) from exc


async def delete_event_session(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
) -> None:
    async with db.begin():
        session = await db.get(EventSession, session_id)
        if session is None:
            raise SessionNotFoundError("Сессия не найдена.")

        all_done_participant = await db.scalar(
            select(Participant.id)
            .join(Visit, Visit.participant_id == Participant.id)
            .where(Participant.session_id == session_id)
            .group_by(Participant.id)
            .having(func.count(Visit.station_id) >= 5)
            .limit(1)
        )
        if all_done_participant is not None:
            raise SessionHasAllDoneError(
                "В сессии есть участники, прошедшие все 5 станций. "
                "Удаление сессии уничтожило бы метрику 5/5."
            )
        await db.delete(session)


async def cleanup_event_session(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    now: datetime | None = None,
) -> int:
    """Manually archive incomplete participants of a session."""
    current = ensure_utc(now or utcnow())
    async with db.begin():
        session = await db.get(EventSession, session_id)
        if session is None:
            raise SessionNotFoundError("Сессия не найдена.")

        visit_count = _visit_count_expression()
        result = await db.execute(
            update(Participant)
            .where(
                Participant.session_id == session_id,
                Participant.archived_at.is_(None),
                visit_count < 5,
            )
            .values(archived_at=current)
        )
        return int(result.rowcount or 0)


# ---------------------------------------------------------------------------
# Programs (editable content for /block1)
# ---------------------------------------------------------------------------

_PROGRAM_FIELDS = {
    "direction_code",
    "program_code",
    "title",
    "qualification",
    "additional_professions",
    "after_9",
    "after_11",
    "tuition_cost",
    "sort_order",
    "is_active",
}


async def create_program(db: AsyncSession, *, data: dict[str, Any]) -> Program:
    values = {key: data.get(key) for key in _PROGRAM_FIELDS if key in data}
    values.setdefault("sort_order", 0)
    values.setdefault("is_active", True)
    try:
        async with db.begin():
            program = Program(id=uuid.uuid4(), **values)
            db.add(program)
            await db.flush()
            return program
    except IntegrityError as exc:
        raise ProgramConflictError(
            "Программа с таким кодом уже есть в этом направлении."
        ) from exc


async def update_program(
    db: AsyncSession,
    *,
    program_id: uuid.UUID,
    changes: dict[str, Any],
) -> Program:
    try:
        async with db.begin():
            program = await db.get(Program, program_id)
            if program is None:
                raise ProgramNotFoundError("Программа не найдена.")
            for key, value in changes.items():
                if key in _PROGRAM_FIELDS:
                    setattr(program, key, value)
            await db.flush()
            return program
    except IntegrityError as exc:
        raise ProgramConflictError(
            "Программа с таким кодом уже есть в этом направлении."
        ) from exc


async def delete_program(db: AsyncSession, *, program_id: uuid.UUID) -> None:
    async with db.begin():
        program = await db.get(Program, program_id)
        if program is None:
            raise ProgramNotFoundError("Программа не найдена.")
        await db.delete(program)


async def list_programs(
    db: AsyncSession,
    *,
    active_only: bool = False,
) -> list[Program]:
    statement = select(Program).order_by(
        Program.direction_code,
        Program.sort_order,
        Program.program_code,
    )
    if active_only:
        statement = statement.where(Program.is_active.is_(True))
    return list((await db.execute(statement)).scalars().all())


# ---------------------------------------------------------------------------
# Participants
# ---------------------------------------------------------------------------


async def list_participants(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    include_archived: bool = True,
    limit: int = 500,
    query: str | None = None,
) -> dict[str, Any]:
    visit_count = _visit_count_expression()
    filters = [Participant.session_id == session_id]
    if not include_archived:
        filters.append(Participant.archived_at.is_(None))
    if query:
        normalized_query = query.strip().upper()
        if normalized_query:
            filters.append(
                Participant.ticket_code.ilike(f"%{normalized_query}%")
            )

    total = int(
        (
            await db.scalar(
                select(func.count(Participant.id)).where(*filters)
            )
            or 0
        )
    )

    statement = (
        select(
            Participant.id.label("id"),
            Participant.ticket_code.label("ticket_code"),
            Participant.created_at.label("created_at"),
            Participant.last_seen_at.label("last_seen_at"),
            Participant.reset_at.label("reset_at"),
            Participant.archived_at.label("archived_at"),
            visit_count.label("stations_passed"),
        )
        .where(*filters)
        .order_by(Participant.created_at.desc(), Participant.ticket_code)
        .limit(limit)
    )
    rows = (await db.execute(statement)).mappings().all()
    items = [
        {
            "id": row["id"],
            "ticket_code": row["ticket_code"],
            "created_at": row["created_at"],
            "last_seen_at": row["last_seen_at"],
            "reset_at": row["reset_at"],
            "archived_at": row["archived_at"],
            "stations_passed": int(row["stations_passed"] or 0),
            "all_done": int(row["stations_passed"] or 0) >= 5,
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit}


async def reset_participant_progress(
    db: AsyncSession,
    *,
    participant_id: uuid.UUID,
    now: datetime | None = None,
) -> Participant:
    current = ensure_utc(now or utcnow())
    async with db.begin():
        participant = await db.get(Participant, participant_id)
        if participant is None:
            raise ParticipantNotFoundError("Участник не найден.")
        await db.execute(
            delete(Visit).where(Visit.participant_id == participant_id)
        )
        participant.reset_at = current
        participant.last_seen_at = current
        return participant


async def delete_archived_participant(
    db: AsyncSession,
    *,
    participant_id: uuid.UUID,
) -> str:
    async with db.begin():
        participant = await db.get(Participant, participant_id)
        if participant is None:
            raise ParticipantNotFoundError("Участник не найден.")
        if participant.archived_at is None:
            raise ParticipantNotArchivedError(
                "Удалять можно только архивированных участников."
            )
        ticket_code = participant.ticket_code
        await db.delete(participant)
        return ticket_code


async def import_participants(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    ticket_codes: list[str],
    now: datetime | None = None,
) -> dict[str, int]:
    """Import only ticket_code values with ON CONFLICT DO NOTHING.

    No personal data fields are accepted by this function at all.
    """
    current = ensure_utc(now or utcnow())
    normalized: list[str] = []
    seen: set[str] = set()
    invalid = 0
    for raw in ticket_codes:
        candidate = normalize_code(str(raw))
        if not is_valid_code(candidate, 6):
            invalid += 1
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        normalized.append(candidate)

    async with db.begin():
        session = await db.get(EventSession, session_id)
        if session is None:
            raise SessionNotFoundError("Сессия не найдена.")

        inserted = 0
        if normalized:
            dialect_name = db.bind.dialect.name if db.bind is not None else ""
            values = [
                {
                    "id": uuid.uuid4(),
                    "session_id": session_id,
                    "ticket_code": ticket_code,
                    "created_at": current,
                    "last_seen_at": current,
                    "reset_at": None,
                    "archived_at": None,
                }
                for ticket_code in normalized
            ]
            if dialect_name == "postgresql":
                statement = pg_insert(Participant).values(values)
            elif dialect_name == "sqlite":
                statement = sqlite_insert(Participant).values(values)
            else:
                raise RuntimeError(
                    f"Диалект БД {dialect_name!r} не поддерживается для импорта."
                )
            statement = statement.on_conflict_do_nothing(
                index_elements=["ticket_code"]
            ).returning(Participant.ticket_code)
            result = await db.execute(statement)
            inserted = len(result.scalars().all())

    return {
        "received": len(ticket_codes),
        "inserted": inserted,
        "skipped_conflicts": len(normalized) - inserted,
        "invalid": invalid,
    }


# ---------------------------------------------------------------------------
# Station codes
# ---------------------------------------------------------------------------


async def revoke_station_code(
    db: AsyncSession,
    *,
    code_id: uuid.UUID,
    allowed_station_ids: frozenset[int] | None = None,
    now: datetime | None = None,
) -> StationCode:
    current = ensure_utc(now or utcnow())
    async with db.begin():
        code_row = await db.scalar(
            select(StationCode)
            .where(StationCode.id == code_id)
            .with_for_update()
        )
        if code_row is None:
            raise StationCodeNotFoundError("Код станции не найден.")
        if (
            allowed_station_ids is not None
            and code_row.station_id not in allowed_station_ids
        ):
            raise StationCodeAccessDeniedError(
                "Эта станция не относится к вашим станциям."
            )
        if code_row.revoked_at is None:
            code_row.revoked_at = current
        return code_row
