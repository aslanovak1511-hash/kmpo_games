from __future__ import annotations

import uuid
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EventSession, Participant, Visit
from app.services.dashboard import TOTAL_STATIONS, get_dashboard
from app.timeutils import excel_local

_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="004C79")
_HEADER_ALIGNMENT = Alignment(horizontal="center", vertical="center")


def _write_header(worksheet: Worksheet, headers: list[str], widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(index)].width = width

    cells = []
    for title in headers:
        cell = WriteOnlyCell(worksheet, value=title)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGNMENT
        cells.append(cell)
    worksheet.append(cells)
    worksheet.freeze_panes = "A2"


async def build_export(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
) -> tuple[bytes, str] | None:
    """Build the four-sheet Excel workbook for one session."""
    session = await db.get(EventSession, session_id)
    if session is None:
        return None

    dashboard = await get_dashboard(db, session_id=session_id)
    if dashboard is None:
        return None

    visit_count = (
        select(func.count(Visit.station_id))
        .select_from(Visit)
        .where(Visit.participant_id == Participant.id)
        .correlate(Participant)
        .scalar_subquery()
    )

    participants_statement = (
        select(
            Participant.ticket_code.label("ticket_code"),
            Participant.created_at.label("created_at"),
            Participant.last_seen_at.label("last_seen_at"),
            Participant.archived_at.label("archived_at"),
            visit_count.label("stations_passed"),
        )
        .where(Participant.session_id == session_id)
        .order_by(Participant.created_at, Participant.ticket_code)
    )
    participant_rows = (
        await db.execute(participants_statement)
    ).mappings().all()

    all_done_ids = (
        select(Participant.id)
        .join(Visit, Visit.participant_id == Participant.id)
        .where(Participant.session_id == session_id)
        .group_by(Participant.id)
        .having(func.count(Visit.station_id) >= TOTAL_STATIONS)
        .subquery()
    )
    all_done_visits_statement = (
        select(
            Participant.ticket_code.label("ticket_code"),
            Visit.station_id.label("station_id"),
            Visit.visited_at.label("visited_at"),
        )
        .join(Visit, Visit.participant_id == Participant.id)
        .where(
            Participant.session_id == session_id,
            Participant.id.in_(select(all_done_ids.c.id)),
        )
        .order_by(Participant.ticket_code, Visit.station_id)
    )
    all_done_rows = (
        await db.execute(all_done_visits_statement)
    ).mappings().all()
    all_done_progress: dict[str, list[Any]] = {}
    for row in all_done_rows:
        values = all_done_progress.setdefault(
            row["ticket_code"], [None] * TOTAL_STATIONS
        )
        station_index = int(row["station_id"]) - 1
        if 0 <= station_index < TOTAL_STATIONS:
            values[station_index] = excel_local(row["visited_at"])

    workbook = Workbook(write_only=True)

    participants_sheet = workbook.create_sheet("Участники")
    _write_header(
        participants_sheet,
        [
            "ticket_code",
            "event_date",
            "created_at",
            "last_seen_at",
            "stations_passed",
            "all_done",
            "archived_at",
        ],
        [14, 12, 20, 20, 16, 10, 20],
    )
    for row in participant_rows:
        passed = int(row["stations_passed"] or 0)
        participants_sheet.append(
            [
                row["ticket_code"],
                session.event_date,
                excel_local(row["created_at"]),
                excel_local(row["last_seen_at"]),
                passed,
                "да" if passed >= TOTAL_STATIONS else "нет",
                excel_local(row["archived_at"]) or "",
            ]
        )

    stations_sheet = workbook.create_sheet("По станциям")
    _write_header(
        stations_sheet,
        ["station_id", "station_name", "redeemed_count"],
        [12, 34, 18],
    )
    for station in dashboard["stations"]:
        stations_sheet.append(
            [
                station["station_id"],
                station["station_name"],
                station["redeemed_count"],
            ]
        )

    done_sheet = workbook.create_sheet("Прошли всё")
    _write_header(
        done_sheet,
        ["ticket_code", "visited_1", "visited_2", "visited_3", "visited_4", "visited_5"],
        [14, 20, 20, 20, 20, 20],
    )
    for ticket_code in sorted(all_done_progress):
        done_sheet.append([ticket_code, *all_done_progress[ticket_code]])

    summary_sheet = workbook.create_sheet("Сводка")
    _write_header(
        summary_sheet,
        ["event_date", "registered", "started", "all_done", "conversion_%"],
        [12, 12, 12, 12, 14],
    )
    summary_sheet.append(
        [
            session.event_date,
            dashboard["registered"],
            dashboard["started"],
            dashboard["all_done"],
            dashboard["conversion"],
        ]
    )

    buffer = BytesIO()
    workbook.save(buffer)
    filename = (
        f"open_day_{session.event_date.isoformat()}_{session.session_code}.xlsx"
    )
    return buffer.getvalue(), filename
