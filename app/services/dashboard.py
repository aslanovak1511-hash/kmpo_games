from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EventSession, Participant, Station, Visit

TOTAL_STATIONS = 5


async def list_session_summaries(db: AsyncSession) -> list[dict[str, Any]]:
    """Summaries for all sessions: registered started all_done per session."""
    per_participant = (
        select(
            Participant.session_id.label("session_id"),
            Participant.id.label("participant_id"),
            func.count(Visit.station_id).label("visits"),
        )
        .select_from(Participant)
        .outerjoin(Visit, Visit.participant_id == Participant.id)
        .where(Participant.archived_at.is_(None))
        .group_by(Participant.session_id, Participant.id)
        .cte("session_participants")
    )

    statement = (
        select(
            EventSession.id.label("id"),
            EventSession.event_date.label("event_date"),
            EventSession.session_code.label("session_code"),
            EventSession.starts_at.label("starts_at"),
            EventSession.ends_at.label("ends_at"),
            func.count(per_participant.c.participant_id).label("registered"),
            func.count(per_participant.c.participant_id)
            .filter(per_participant.c.visits > 0)
            .label("started"),
            func.count(per_participant.c.participant_id)
            .filter(per_participant.c.visits >= TOTAL_STATIONS)
            .label("all_done"),
        )
        .select_from(EventSession)
        .outerjoin(
            per_participant,
            per_participant.c.session_id == EventSession.id,
        )
        .group_by(
            EventSession.id,
            EventSession.event_date,
            EventSession.session_code,
            EventSession.starts_at,
            EventSession.ends_at,
        )
        .order_by(
            EventSession.event_date.desc(),
            EventSession.starts_at.desc(),
            EventSession.created_at.desc(),
        )
    )

    rows = (await db.execute(statement)).mappings().all()
    return [
        {
            "id": row["id"],
            "event_date": row["event_date"],
            "session_code": row["session_code"],
            "starts_at": row["starts_at"],
            "ends_at": row["ends_at"],
            "registered": int(row["registered"] or 0),
            "started": int(row["started"] or 0),
            "all_done": int(row["all_done"] or 0),
        }
        for row in rows
    ]


async def get_dashboard(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
) -> dict[str, Any] | None:
    sessions = await list_session_summaries(db)
    current = next((item for item in sessions if item["id"] == session_id), None)
    if current is None:
        return None

    # CTE + FILTER: одна строка на участника, затем агрегаты и воронка.
    per_participant = (
        select(
            Participant.id.label("participant_id"),
            func.count(Visit.station_id).label("visits"),
        )
        .select_from(Participant)
        .outerjoin(Visit, Visit.participant_id == Participant.id)
        .where(
            Participant.session_id == session_id,
            Participant.archived_at.is_(None),
        )
        .group_by(Participant.id)
        .cte("dashboard_participants")
    )

    stats_statement = select(
        func.count(per_participant.c.participant_id).label("registered"),
        func.count(per_participant.c.participant_id)
        .filter(per_participant.c.visits > 0)
        .label("started"),
        func.count(per_participant.c.participant_id)
        .filter(per_participant.c.visits >= TOTAL_STATIONS)
        .label("all_done"),
        *[
            func.count(per_participant.c.participant_id)
            .filter(per_participant.c.visits >= level)
            .label(f"reached_{level}")
            for level in range(1, TOTAL_STATIONS + 1)
        ],
    ).select_from(per_participant)

    stats_row = (await db.execute(stats_statement)).mappings().one()
    registered = int(stats_row["registered"] or 0)
    started = int(stats_row["started"] or 0)
    all_done = int(stats_row["all_done"] or 0)
    conversion = round(all_done / registered * 100, 1) if registered else 0.0

    # Станции: CTE по визитам участников выбранной сессии.
    session_visits = (
        select(
            Visit.station_id.label("station_id"),
            func.count(Visit.participant_id).label("redeemed_count"),
        )
        .select_from(Visit)
        .join(Participant, Participant.id == Visit.participant_id)
        .where(
            Participant.session_id == session_id,
            Participant.archived_at.is_(None),
        )
        .group_by(Visit.station_id)
        .cte("session_station_visits")
    )

    stations_statement = (
        select(
            Station.id.label("station_id"),
            Station.name.label("station_name"),
            Station.kind.label("kind"),
            func.coalesce(session_visits.c.redeemed_count, 0).label(
                "redeemed_count"
            ),
        )
        .select_from(Station)
        .outerjoin(
            session_visits,
            session_visits.c.station_id == Station.id,
        )
        .order_by(Station.sort_order, Station.id)
    )
    stations = [
        {
            "station_id": int(row["station_id"]),
            "station_name": row["station_name"],
            "kind": row["kind"],
            "redeemed_count": int(row["redeemed_count"] or 0),
        }
        for row in (await db.execute(stations_statement)).mappings().all()
    ]

    return {
        "session": current,
        "registered": registered,
        "started": started,
        "all_done": all_done,
        "conversion": conversion,
        "stations": stations,
        "funnel": {
            f"reached_{level}": int(stats_row[f"reached_{level}"] or 0)
            for level in range(1, TOTAL_STATIONS + 1)
        },
        "sessions": sessions,
    }
