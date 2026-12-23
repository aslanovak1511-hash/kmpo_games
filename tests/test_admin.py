from __future__ import annotations

import uuid
from datetime import timedelta
from io import BytesIO

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.models import EventSession, Participant, Program, ScheduleImage
from tests.helpers import (
    add_visits,
    make_participant,
    make_session,
    png_bytes,
    utcnow,
)


async def test_dashboard_counts_and_funnel(db_factory, admin_client):
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")

        # 0 визитов — зарегистрирован, но не начал
        await make_participant(db, session_id=session.id, ticket_code="ZERO00")
        # 2 визита
        p2 = await make_participant(db, session_id=session.id, ticket_code="TWO234")
        await add_visits(db, participant_id=p2.id, station_ids=[1, 2])
        # 5 визитов
        p5 = await make_participant(db, session_id=session.id, ticket_code="FIVE55")
        await add_visits(
            db, participant_id=p5.id, station_ids=[1, 2, 3, 4, 5]
        )
        session_id = session.id

    response = await admin_client.get(
        "/api/admin/dashboard", params={"session_id": str(session_id)}
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["registered"] == 3
    assert data["started"] == 2
    assert data["all_done"] == 1
    assert data["conversion"] == 33.3
    assert data["funnel"] == {
        "reached_1": 2,
        "reached_2": 2,
        "reached_3": 1,
        "reached_4": 1,
        "reached_5": 1,
    }
    by_station = {item["station_id"]: item for item in data["stations"]}
    assert by_station[1]["redeemed_count"] == 2
    assert by_station[3]["redeemed_count"] == 1
    assert by_station[5]["redeemed_count"] == 1


async def test_export_excel_structure_and_rows(db_factory, admin_client):
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        done = await make_participant(
            db, session_id=session.id, ticket_code="DONE55"
        )
        await add_visits(
            db, participant_id=done.id, station_ids=[1, 2, 3, 4, 5]
        )
        await make_participant(
            db, session_id=session.id, ticket_code="PART23"
        )
        session_id = session.id

    response = await admin_client.get(
        "/api/admin/export", params={"session_id": str(session_id)}
    )
    assert response.status_code == 200, response.text
    assert (
        "spreadsheetml" in response.headers["content-type"]
    )
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["content-disposition"].endswith('.xlsx"')

    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == [
        "Участники",
        "По станциям",
        "Прошли всё",
        "Сводка",
    ]

    participants_sheet = workbook["Участники"]
    headers = [cell.value for cell in participants_sheet[1]]
    assert headers == [
        "ticket_code",
        "event_date",
        "created_at",
        "last_seen_at",
        "stations_passed",
        "all_done",
        "archived_at",
    ]
    tickets = {
        row[0]: row
        for row in participants_sheet.iter_rows(min_row=2, values_only=True)
    }
    assert set(tickets) == {"DONE55", "PART23"}
    assert tickets["DONE55"][4] == 5
    assert tickets["DONE55"][5] == "да"
    assert tickets["PART23"][4] == 0
    assert tickets["PART23"][5] == "нет"

    stations_sheet = workbook["По станциям"]
    station_rows = list(stations_sheet.iter_rows(min_row=2, values_only=True))
    assert len(station_rows) == 5
    counts = {row[0]: row[2] for row in station_rows}
    assert counts[1] == 1
    assert counts[5] == 1

    done_sheet = workbook["Прошли всё"]
    done_rows = list(done_sheet.iter_rows(min_row=2, values_only=True))
    assert len(done_rows) == 1
    assert done_rows[0][0] == "DONE55"
    assert all(value is not None for value in done_rows[0][1:6])

    summary_sheet = workbook["Сводка"]
    summary = list(summary_sheet.iter_rows(min_row=2, values_only=True))
    assert summary[0][1:] == (2, 1, 1, 50.0)


async def test_schedule_upload_deactivates_old_and_blocks_active_delete(
    db_factory, admin_client
):
    first = await admin_client.post(
        "/api/admin/schedule/upload",
        files={"file": ("first.png", png_bytes(), "image/png")},
    )
    assert first.status_code == 200, first.text
    first_data = first.json()
    assert first_data["is_active"] is True

    second = await admin_client.post(
        "/api/admin/schedule/upload",
        files={"file": ("second.png", png_bytes(), "image/png")},
    )
    assert second.status_code == 200, second.text
    second_data = second.json()

    async with db_factory() as db:
        rows = list(
            (
                await db.execute(
                    select(ScheduleImage).order_by(ScheduleImage.uploaded_at)
                )
            ).scalars().all()
        )
        assert len(rows) == 2
        active = [row for row in rows if row.is_active]
        assert len(active) == 1
        assert active[0].id == uuid.UUID(second_data["id"])

    delete_active = await admin_client.delete(
        f"/api/admin/schedule/{second_data['id']}"
    )
    assert delete_active.status_code == 409
    assert delete_active.json()["status"] == "active_schedule_image"

    delete_inactive = await admin_client.delete(
        f"/api/admin/schedule/{first_data['id']}"
    )
    assert delete_inactive.status_code == 200

    async with db_factory() as db:
        rows = list((await db.execute(select(ScheduleImage))).scalars().all())
        assert len(rows) == 1
        assert rows[0].is_active is True


async def test_schedule_download_and_invalid_upload(db_factory, admin_client):
    upload = await admin_client.post(
        "/api/admin/schedule/upload",
        files={"file": ("schedule.png", png_bytes(), "image/png")},
    )
    assert upload.status_code == 200
    image_id = upload.json()["id"]

    download = await admin_client.get("/api/schedule/download")
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("image/png")
    assert "attachment" in download.headers["content-disposition"]
    assert download.content[:8] == b"\x89PNG\r\n\x1a\n"

    public_image = await admin_client.get(
        f"/schedule/image/{image_id}"
    )
    assert public_image.status_code == 200
    assert public_image.content[:4] == b"\x89PNG"

    invalid = await admin_client.post(
        "/api/admin/schedule/upload",
        files={"file": ("bad.png", b"not-an-image", "image/png")},
    )
    assert invalid.status_code == 400
    assert invalid.json()["status"] == "invalid_image"

    async with db_factory() as db:
        rows = list((await db.execute(select(ScheduleImage))).scalars().all())
        assert len(rows) == 1


async def test_teacher_limited_to_own_stations_and_no_dashboard(
    teacher_client, db_factory
):
    denied = await teacher_client.post(
        "/api/admin/station-codes", json={"station_id": 2}
    )
    assert denied.status_code == 403
    assert denied.json()["status"] == "station_access_denied"

    allowed = await teacher_client.post(
        "/api/admin/station-codes", json={"station_id": 1}
    )
    assert allowed.status_code == 201, allowed.text
    data = allowed.json()
    assert data["station_id"] == 1
    assert data["status"] == "active"
    assert data["created_by"] == "teacher"
    assert len(data["code"]) == 12

    dashboard = await teacher_client.get("/api/admin/dashboard")
    assert dashboard.status_code == 403
    assert dashboard.json()["status"] == "admin_required"

    revoke = await teacher_client.post(
        f"/api/admin/station-codes/{data['id']}/revoke"
    )
    assert revoke.status_code == 200
    assert revoke.json()["status"] == "revoked"


async def test_admin_session_code_crud_and_conflict(admin_client, db_factory):
    created = await admin_client.post(
        "/api/admin/sessions",
        json={
            "event_date": "2026-12-23",
            "starts_at": "2026-12-23T10:00:00",
            "ends_at": "2026-12-23T16:00:00",
        },
    )
    assert created.status_code == 201, created.text
    session = created.json()
    assert len(session["session_code"]) == 6
    assert session["session_code"].isalnum()

    duplicate = await admin_client.post(
        "/api/admin/sessions",
        json={
            "event_date": "2026-12-24",
            "starts_at": "2026-12-24T10:00:00",
            "ends_at": "2026-12-24T16:00:00",
            "session_code": session["session_code"],
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["status"] == "session_code_conflict"

    updated = await admin_client.patch(
        f"/api/admin/sessions/{session['id']}",
        json={"event_date": "2026-12-25"},
    )
    assert updated.status_code == 200
    assert updated.json()["event_date"] == "2026-12-25"

    bad_period = await admin_client.patch(
        f"/api/admin/sessions/{session['id']}",
        json={"ends_at": "2026-12-23T09:00:00"},
    )
    assert bad_period.status_code == 422

    deleted = await admin_client.delete(
        f"/api/admin/sessions/{session['id']}"
    )
    assert deleted.status_code == 200

    async with db_factory() as db:
        assert await db.get(EventSession, uuid.UUID(session["id"])) is None


async def test_manual_session_cleanup_archives_only_incomplete(
    admin_client, db_factory
):
    async with db_factory() as db:
        session = await make_session(db, code="CLEAN1")
        incomplete = await make_participant(
            db, session_id=session.id, ticket_code="INC001"
        )
        await add_visits(db, participant_id=incomplete.id, station_ids=[1])
        done = await make_participant(
            db, session_id=session.id, ticket_code="DONE01"
        )
        await add_visits(
            db, participant_id=done.id, station_ids=[1, 2, 3, 4, 5]
        )
        session_id = session.id
        incomplete_id = incomplete.id
        done_id = done.id

    response = await admin_client.post(
        f"/api/admin/sessions/{session_id}/cleanup"
    )
    assert response.status_code == 200
    assert response.json()["archived"] == 1

    async with db_factory() as db:
        assert (await db.get(Participant, incomplete_id)).archived_at is not None
        assert (await db.get(Participant, done_id)).archived_at is None

    # Сессию с 5/5 удалить нельзя.
    blocked = await admin_client.delete(f"/api/admin/sessions/{session_id}")
    assert blocked.status_code == 409
    assert blocked.json()["status"] == "session_has_all_done"


async def test_participant_reset_and_archived_delete(admin_client, db_factory):
    async with db_factory() as db:
        session = await make_session(db, code="RESET1")
        active = await make_participant(
            db, session_id=session.id, ticket_code="ACT123"
        )
        await add_visits(db, participant_id=active.id, station_ids=[1, 2, 3])

        archived = await make_participant(
            db,
            session_id=session.id,
            ticket_code="ARC123",
            archived_at=utcnow() - timedelta(days=2),
        )
        active_id = active.id
        archived_id = archived.id

    reset = await admin_client.post(
        f"/api/admin/participants/{active_id}/reset"
    )
    assert reset.status_code == 200
    assert reset.json()["stations_passed"] == 0

    me = await admin_client.get(
        "/api/admin/participants",
        params={"session_id": str(session.id)},
    )
    assert me.status_code == 200
    items = {item["ticket_code"]: item for item in me.json()["items"]}
    assert items["ACT123"]["stations_passed"] == 0
    assert items["ACT123"]["reset_at"] is not None

    delete_active = await admin_client.delete(
        f"/api/admin/participants/{active_id}"
    )
    assert delete_active.status_code == 409
    assert delete_active.json()["status"] == "participant_not_archived"

    delete_archived = await admin_client.delete(
        f"/api/admin/participants/{archived_id}"
    )
    assert delete_archived.status_code == 200

    async with db_factory() as db:
        assert await db.get(Participant, archived_id) is None


async def test_program_crud_and_public_page(admin_client, db_factory):
    created = await admin_client.post(
        "/api/admin/programs",
        json={
            "direction_code": "it",
            "program_code": "09.02.06",
            "title": "Сетевое и системное администрирование",
            "qualification": "Сетевой и системный администратор",
            "additional_professions": "Монтажник оборудования",
            "after_9": {
                "duration": "3 года 10 месяцев",
                "budget": 20,
                "paid": 40,
            },
            "tuition_cost": 260000,
            "sort_order": 1,
            "is_active": True,
        },
    )
    assert created.status_code == 201, created.text
    program = created.json()

    duplicate = await admin_client.post(
        "/api/admin/programs",
        json={
            "direction_code": "it",
            "program_code": "09.02.06",
            "title": "Дубликат",
            "qualification": "Дубликат",
        },
    )
    assert duplicate.status_code == 409

    updated = await admin_client.patch(
        f"/api/admin/programs/{program['id']}",
        json={"title": "Обновлённое название", "tuition_cost": 280000},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Обновлённое название"

    page = await admin_client.get("/block1")
    assert page.status_code == 200
    assert "Информационные технологии" in page.text
    assert "09.02.06" in page.text
    assert "Обновлённое название" in page.text

    deleted = await admin_client.delete(
        f"/api/admin/programs/{program['id']}"
    )
    assert deleted.status_code == 200

    async with db_factory() as db:
        remaining = list((await db.execute(select(Program))).scalars().all())
        assert remaining == []


async def test_import_participants_only_codes(admin_client, db_factory):
    async with db_factory() as db:
        session = await make_session(db, code="IMPORT")
        await make_participant(db, session_id=session.id, ticket_code="EXST23")
        session_id = session.id

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["ticket_code", "ФИО", "Телефон"])
    sheet.append(["NEWC23", "Иванов Иван", "+79990000000"])
    sheet.append(["EXST23", "Дубликат", "+70000000000"])
    sheet.append(["bad!", "Некорректный", ""])
    buffer = BytesIO()
    workbook.save(buffer)

    response = await admin_client.post(
        "/api/admin/participants/import",
        params={"session_id": str(session_id)},
        files={
            "file": (
                "participants.xlsx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["received"] == 3
    assert result["inserted"] == 1
    assert result["skipped_conflicts"] == 1
    assert result["invalid"] == 1

    async with db_factory() as db:
        codes = [
            row.ticket_code
            for row in (
                await db.execute(
                    select(Participant).where(
                        Participant.session_id == session_id
                    )
                )
            ).scalars().all()
        ]
        assert sorted(codes) == ["EXST23", "NEWC23"]


async def test_no_personal_data_columns_exist():
    forbidden = {
        "full_name",
        "first_name",
        "last_name",
        "phone",
        "email",
        "device_hash",
        "passport",
        "birth_date",
        "birthday",
    }
    from app.db import Base

    for table in Base.metadata.sorted_tables:
        columns = {column.name.lower() for column in table.columns}
        leaked = columns & forbidden
        assert not leaked, f"ПД-колонки в таблице {table.name}: {leaked}"


async def test_cron_cleanup_requires_bearer_secret(client, db_factory):
    async with db_factory() as db:
        session = await make_session(
            db,
            code="CRON01",
            starts_delta=timedelta(hours=-4),
            ends_delta=timedelta(hours=-2),
        )
        participant = await make_participant(
            db, session_id=session.id, ticket_code="CRONPT"
        )
        await add_visits(
            db, participant_id=participant.id, station_ids=[1, 2]
        )
        participant_id = participant.id

    denied = await client.post("/api/cron/cleanup")
    assert denied.status_code == 401

    allowed = await client.post(
        "/api/cron/cleanup",
        headers={
            "Authorization": "Bearer test-cron-secret-0123456789abcdef0123456789"
        },
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["stats"]["archived_by_session_end"] == 1

    async with db_factory() as db:
        refreshed = await db.get(Participant, participant_id)
        assert refreshed.archived_at is not None
