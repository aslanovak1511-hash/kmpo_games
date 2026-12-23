from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.models import Event, Visit
from app.services import codes
from tests.helpers import (
    add_visits,
    make_participant,
    make_session,
    make_station_code,
    utcnow,
)


def test_generate_code_uses_safe_alphabet_and_length():
    assert codes.CODE_ALPHABET == "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for length in (6, 12):
        value = codes.generate_code(length)
        assert len(value) == length
        assert set(value) <= set(codes.CODE_ALPHABET)
    sample = "".join(codes.generate_code(12) for _ in range(200))
    assert not (set(sample) & set("IO01"))
    assert codes.normalize_code(" ab c234 ") == "AB C234"


async def test_init_creates_participant_only_for_active_session(db_factory, client):
    async with db_factory() as db:
        await make_session(
            db,
            code="ACTVE2",
        )

    response = await client.post(
        "/api/participant/init", json={"session_code": "actve2"}
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["ticket_code"]) == 6
    assert data["visited"] == []
    assert data["total"] == 5
    assert data["all_done"] is False

    missing = await client.post(
        "/api/participant/init", json={"session_code": "ZZZZ23"}
    )
    assert missing.status_code == 404
    assert missing.json()["status"] == "session_not_found"


async def test_redeem_expired_code_returns_410(db_factory, client):
    now = utcnow()
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        participant = await make_participant(
            db, session_id=session.id, ticket_code="TICKET"
        )
        await make_station_code(
            db,
            station_id=1,
            code="EXPIREDCODE1",
            expires_at=now - timedelta(minutes=1),
        )
        participant_id = participant.id

    response = await client.post(
        "/api/code/redeem",
        json={"station_code": "EXPIREDCODE1"},
        headers={"X-Participant-Id": str(participant_id)},
    )
    assert response.status_code == 410
    assert response.json()["status"] == "code_expired"


async def test_repeated_scan_returns_409_and_does_not_duplicate_visit(
    db_factory, client
):
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        participant = await make_participant(
            db, session_id=session.id, ticket_code="TICKET"
        )
        code_row = await make_station_code(
            db, station_id=2, code="VALIDCODE123"
        )
        participant_id = participant.id

    headers = {"X-Participant-Id": str(participant_id)}
    first = await client.post(
        "/api/code/redeem",
        json={"station_code": code_row.code},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["station_id"] == 2

    second = await client.post(
        "/api/code/redeem",
        json={"station_code": code_row.code},
        headers=headers,
    )
    assert second.status_code == 409
    assert second.json()["status"] == "already_visited"

    async with db_factory() as db:
        count = await db.scalar(select(func.count()).select_from(Visit))
        assert count == 1


async def test_revoked_station_code_returns_403(db_factory, client):
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        participant = await make_participant(
            db, session_id=session.id, ticket_code="TICKET"
        )
        revoked = await make_station_code(
            db,
            station_id=3,
            code="REVOKEDCODE1",
            revoked_at=utcnow(),
        )
        participant_id = participant.id

    response = await client.post(
        "/api/code/redeem",
        json={"station_code": revoked.code},
        headers={"X-Participant-Id": str(participant_id)},
    )
    assert response.status_code == 403
    assert response.json()["status"] == "code_revoked"


async def test_restore_progress_and_rate_limit(db_factory, client):
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        participant = await make_participant(
            db, session_id=session.id, ticket_code="REST23"
        )
        await add_visits(db, participant_id=participant.id, station_ids=[1, 2])
        participant_id = participant.id

    restored = await client.post(
        "/api/participant/restore", json={"ticket_code": "rest23"}
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["participant_id"] == str(participant_id)
    assert body["visited"] == [1, 2]

    for _ in range(9):
        again = await client.post(
            "/api/participant/restore", json={"ticket_code": "REST23"}
        )
        assert again.status_code == 200

    limited = await client.post(
        "/api/participant/restore", json={"ticket_code": "REST23"}
    )
    assert limited.status_code == 429
    assert limited.json()["status"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1

    unknown = await client.post(
        "/api/participant/restore",
        json={"ticket_code": "ZZZZZZ"},
    )
    assert unknown.status_code == 429  # лимит уже исчерпан для этого IP


async def test_redeem_code_expired_check_uses_ttl(db_factory):
    now = utcnow()
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        participant = await make_participant(
            db, session_id=session.id, ticket_code="TICKET"
        )
        issue = await codes.create_station_code(
            db, station_id=1, created_by="teacher", now=now
        )
        assert issue.expires_at == now + timedelta(minutes=30)

    async with db_factory() as db:
        result = await codes.redeem_station_code(
            db,
            station_code=issue.code,
            participant_id=participant.id,
            now=now + timedelta(minutes=31),
        )
    assert result.status == codes.RedeemStatus.CODE_EXPIRED


async def test_vk_and_max_clicks_credit_stations_once(db_factory, client):
    async with db_factory() as db:
        session = await make_session(db, code="SESS23")
        participant = await make_participant(
            db, session_id=session.id, ticket_code="CLICK2"
        )
        participant_id = participant.id

    headers = {"X-Participant-Id": str(participant_id)}

    vk = await client.post(
        "/api/event", json={"kind": "vk_click"}, headers=headers
    )
    assert vk.status_code == 200, vk.text
    assert vk.json()["station_id"] == 4
    assert vk.json()["visit_recorded"] is True

    vk_again = await client.post(
        "/api/event", json={"kind": "vk_click"}, headers=headers
    )
    assert vk_again.status_code == 200
    assert vk_again.json()["visit_recorded"] is False

    max_click = await client.post(
        "/api/event", json={"kind": "max_click"}, headers=headers
    )
    assert max_click.status_code == 200
    assert max_click.json()["station_id"] == 5

    async with db_factory() as db:
        visit_count = await db.scalar(select(func.count()).select_from(Visit))
        event_count = await db.scalar(select(func.count()).select_from(Event))
        assert visit_count == 2
        assert event_count == 3


async def test_station_code_issue_for_click_station_is_rejected(db_factory):
    async with db_factory() as db:
        try:
            await codes.create_station_code(
                db, station_id=4, created_by="teacher"
            )
        except codes.StationUnavailableError:
            pass
        else:
            raise AssertionError("expected StationUnavailableError")
