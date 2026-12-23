from __future__ import annotations

from datetime import timedelta

from app.services import codes
from tests.helpers import make_session, png_bytes, utcnow


async def test_home_and_static_pages(client):
    home = await client.get("/")
    assert home.status_code == 200
    assert "Добро пожаловать в Колледж Президентской академии" in home.text
    assert "Начать маршрут" in home.text
    assert "У меня уже есть код" in home.text

    block1 = await client.get("/block1")
    assert block1.status_code == 200
    assert "Экономика и управление" in block1.text
    assert "Сервис и право" in block1.text
    assert "Информационные технологии" in block1.text

    schedule = await client.get("/schedule")
    assert schedule.status_code == 200
    assert "Расписание ещё не опубликовано" in schedule.text

    route = await client.get("/route")
    assert route.status_code == 200
    assert "Мой маршрут" in route.text
    assert "Официальная часть" in route.text

    manifest = await client.get("/manifest.json")
    assert manifest.status_code == 200
    assert manifest.json()["display"] == "standalone"

    service_worker = await client.get("/sw.js")
    assert service_worker.status_code == 200
    assert "dod-shell" in service_worker.text


async def test_schedule_page_shows_active_image(admin_client):
    upload = await admin_client.post(
        "/api/admin/schedule/upload",
        files={"file": ("schedule.png", png_bytes(), "image/png")},
    )
    assert upload.status_code == 200
    image_id = upload.json()["id"]

    page = await admin_client.get("/schedule")
    assert page.status_code == 200
    assert f"/schedule/image/{image_id}?v=" in page.text
    assert 'loading="lazy"' in page.text
    assert "Скачать" in page.text


async def test_station_landing_page_validation(client, db_factory):
    now = utcnow()
    async with db_factory() as db:
        await make_session(db, code="PAGE23")
        issue = await codes.create_station_code(
            db, station_id=1, created_by="teacher", now=now
        )
        expired_issue = await codes.create_station_code(
            db,
            station_id=2,
            created_by="teacher",
            now=now - timedelta(minutes=31),
        )
        valid_code = issue.code
        expired_code = expired_issue.code

    valid = await client.get(f"/s/{valid_code}")
    assert valid.status_code == 200
    assert "Официальная часть" in valid.text
    assert "PAGE23" in valid.text

    expired = await client.get(f"/s/{expired_code}")
    assert expired.status_code == 410
    assert "Срок действия кода истёк" in expired.text

    missing = await client.get("/s/NOPE23456789")
    assert missing.status_code == 404
    assert "Код не найден" in missing.text


async def test_admin_login_page_and_redirects(client):
    login_page = await client.get("/admin/login")
    assert login_page.status_code == 200
    assert "Админка мероприятия" in login_page.text

    protected = await client.get("/admin", follow_redirects=False)
    assert protected.status_code in (303, 307)
    assert protected.headers["location"].startswith("/admin/login")

    response = await client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert response.status_code == 401
