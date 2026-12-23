from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from app.models import (
    EventSession,
    Participant,
    StationCode,
    Visit,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def make_session(
    db,
    *,
    code: str = "SESS23",
    starts_delta: timedelta = timedelta(hours=-1),
    ends_delta: timedelta = timedelta(hours=5),
    event_date: date | None = None,
) -> EventSession:
    now = utcnow()
    session = EventSession(
        event_date=event_date or now.date(),
        session_code=code,
        starts_at=now + starts_delta,
        ends_at=now + ends_delta,
    )
    db.add(session)
    await db.commit()
    return session


async def make_participant(
    db,
    *,
    session_id: uuid.UUID,
    ticket_code: str,
    archived_at: datetime | None = None,
    last_seen_at: datetime | None = None,
) -> Participant:
    participant = Participant(
        session_id=session_id,
        ticket_code=ticket_code,
        archived_at=archived_at,
        last_seen_at=last_seen_at or utcnow(),
    )
    db.add(participant)
    await db.commit()
    return participant


async def add_visits(db, *, participant_id: uuid.UUID, station_ids: list[int]) -> None:
    for station_id in station_ids:
        db.add(Visit(participant_id=participant_id, station_id=station_id))
    await db.commit()


async def make_station_code(
    db,
    *,
    station_id: int = 1,
    code: str = "STATIONCODE1",
    created_by: str = "teacher",
    expires_at: datetime | None = None,
    revoked_at: datetime | None = None,
) -> StationCode:
    now = utcnow()
    row = StationCode(
        station_id=station_id,
        code=code,
        created_by=created_by,
        expires_at=expires_at or (now + timedelta(minutes=30)),
        revoked_at=revoked_at,
    )
    db.add(row)
    await db.commit()
    return row


def png_bytes() -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (64, 64), "#004C79").save(buffer, format="PNG")
    return buffer.getvalue()
