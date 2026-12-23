from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models import (
    EventSession,
    Participant,
    ScheduleImage,
    StationCode,
)
from app.services.cleanup import run_cleanup
from tests.helpers import (
    add_visits,
    make_participant,
    make_session,
    utcnow,
)


async def test_cleanup_archives_incomplete_and_keeps_all_done(db_factory, tmp_path):
    now = utcnow()
    upload_dir = tmp_path / "schedule"
    upload_dir.mkdir()

    async with db_factory() as db:
        # Сессия закончилась 2 часа назад: незавершённые архивируются.
        ended = await make_session(
            db,
            code="ENDED1",
            starts_delta=timedelta(hours=-4),
            ends_delta=timedelta(hours=-2),
        )
        incomplete = await make_participant(
            db, session_id=ended.id, ticket_code="INCOMP"
        )
        await add_visits(db, participant_id=incomplete.id, station_ids=[1, 2])

        # Завершённый 5/5 в той же сессии не должен архивироваться.
        completed = await make_participant(
            db, session_id=ended.id, ticket_code="DONE55"
        )
        await add_visits(
            db, participant_id=completed.id, station_ids=[1, 2, 3, 4, 5]
        )

        # Старая сессия с 5/5: сессия и участник защищены.
        old_done_session = await make_session(
            db,
            code="OLDONE",
            starts_delta=timedelta(days=-93),
            ends_delta=timedelta(days=-91),
        )
        protected = await make_participant(
            db, session_id=old_done_session.id, ticket_code="PROT55"
        )
        await add_visits(db, participant_id=protected.id, station_ids=[1, 2, 3, 4, 5])

        # Старая сессия без 5/5: удаляется каскадом.
        old_empty_session = await make_session(
            db,
            code="OLDEMP",
            starts_delta=timedelta(days=-93),
            ends_delta=timedelta(days=-91),
        )
        removable = await make_participant(
            db, session_id=old_empty_session.id, ticket_code="REMOVE"
        )
        await add_visits(db, participant_id=removable.id, station_ids=[1])

        # Архивированный 15 дней назад, но 5/5 — нельзя удалять никогда.
        archived_done = await make_participant(
            db,
            session_id=ended.id,
            ticket_code="ARCH55",
            archived_at=now - timedelta(days=20),
        )
        await add_visits(
            db, participant_id=archived_done.id, station_ids=[1, 2, 3, 4, 5]
        )

        # Старая архивная запись с < 5 визитами удаляется.
        old_archived = await make_participant(
            db,
            session_id=ended.id,
            ticket_code="OLDARC",
            archived_at=now - timedelta(days=15),
        )
        await add_visits(db, participant_id=old_archived.id, station_ids=[1])

        ids = {
            "ended": ended.id,
            "incomplete": incomplete.id,
            "completed": completed.id,
            "old_done_session": old_done_session.id,
            "protected": protected.id,
            "old_empty_session": old_empty_session.id,
            "removable": removable.id,
            "archived_done": archived_done.id,
            "old_archived": old_archived.id,
        }

    async with db_factory() as db:
        stats = await run_cleanup(
            db, now=now, schedule_upload_dir=upload_dir
        )

    # incomplete + removable (сессия старше 90 дней, но ещё не архивирован).
    assert stats.archived_by_session_end == 2
    assert stats.deleted_participants == 1
    assert stats.deleted_sessions == 1

    async with db_factory() as db:
        assert await db.get(Participant, ids["incomplete"]) is not None
        incomplete = await db.get(Participant, ids["incomplete"])
        assert incomplete.archived_at is not None

        completed = await db.get(Participant, ids["completed"])
        assert completed is not None and completed.archived_at is None

        protected = await db.get(Participant, ids["protected"])
        assert protected is not None
        assert await db.get(EventSession, ids["old_done_session"]) is not None

        assert await db.get(Participant, ids["removable"]) is None
        assert await db.get(EventSession, ids["old_empty_session"]) is None

        archived_done = await db.get(Participant, ids["archived_done"])
        assert archived_done is not None
        assert archived_done.archived_at is not None

        assert await db.get(Participant, ids["old_archived"]) is None


async def test_cleanup_deletes_old_codes_and_schedule_files(db_factory, tmp_path):
    now = utcnow()
    upload_dir = tmp_path / "schedule"
    upload_dir.mkdir()

    old_file = upload_dir / "old.png"
    active_file = upload_dir / "active.png"
    old_file.write_bytes(b"old")
    active_file.write_bytes(b"active")

    async with db_factory() as db:
        db.add_all(
            [
                StationCode(
                    station_id=1,
                    code="EXPIREDCODE1",
                    created_by="teacher",
                    expires_at=now - timedelta(days=2),
                ),
                StationCode(
                    station_id=1,
                    code="VALIDCODE123",
                    created_by="teacher",
                    expires_at=now + timedelta(minutes=30),
                ),
            ]
        )
        db.add_all(
            [
                ScheduleImage(
                    filename="old.png",
                    original_name="old.png",
                    is_active=False,
                    uploaded_by="admin",
                    uploaded_at=now - timedelta(days=100),
                ),
                ScheduleImage(
                    filename="active.png",
                    original_name="active.png",
                    is_active=True,
                    uploaded_by="admin",
                    uploaded_at=now - timedelta(days=100),
                ),
            ]
        )
        await db.commit()

    async with db_factory() as db:
        stats = await run_cleanup(
            db, now=now, schedule_upload_dir=upload_dir
        )

    assert stats.deleted_station_codes == 1
    assert stats.deleted_schedule_images == 1
    assert stats.deleted_schedule_files == 1

    async with db_factory() as db:
        codes = list(
            (await db.execute(select(StationCode))).scalars().all()
        )
        assert [item.code for item in codes] == ["VALIDCODE123"]
        images = list(
            (await db.execute(select(ScheduleImage))).scalars().all()
        )
        assert [item.filename for item in images] == ["active.png"]

    assert not old_file.exists()
    assert active_file.exists()
