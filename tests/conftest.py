from __future__ import annotations

import os
from pathlib import Path

# Переменные окружения должны быть заданы ДО импорта app.config.
TEST_DIR = Path(__file__).resolve().parent
TEST_SCHEDULE_DIR = TEST_DIR / "_schedule_tmp"

os.environ.update(
    {
        "DATABASE_URL": "sqlite+aiosqlite:///./tests/_test.db",
        "JWT_SECRET": "test-jwt-secret-0123456789abcdef0123456789",
        "CRON_SECRET": "test-cron-secret-0123456789abcdef0123456789",
        "JWT_TTL_MINUTES": "60",
        "COOKIE_SECURE": "false",
        "ADMIN_LOGIN": "admin",
        "ADMIN_PASSWORD": "AdminPass123!",
        "TEACHER_LOGIN": "teacher",
        "TEACHER_PASSWORD": "TeacherPass123!",
        "TEACHER_STATION_IDS": "1",
        "YANDEX_METRIKA_ID": "",
        "APP_ENV": "test",
        "APP_BASE_URL": "http://test",
        "CLEANUP_ENABLED": "false",
        "SCHEDULE_UPLOAD_DIR": str(TEST_SCHEDULE_DIR),
        "STATION_CODE_TTL_MINUTES": "30",
        "RESTORE_RATE_LIMIT_PER_MINUTE": "10",
    }
)

import pytest  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import Base, get_db  # noqa: E402
import app.models as models  # noqa: E402
from app.routers import participant as participant_router  # noqa: E402
from app.routers import auth_api as auth_router  # noqa: E402


STATION_SEEDS = [
    (1, "Официальная часть", "qr", 1),
    (2, "Мастер-класс 1", "qr", 2),
    (3, "Мастер-класс 2", "qr", 3),
    (4, "Подписка ВК", "click", 4),
    (5, "Подписка MAX", "click", 5),
]


@pytest.fixture
async def engine():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all(
            [
                models.Station(
                    id=station_id,
                    name=name,
                    kind=kind,
                    sort_order=sort_order,
                )
                for station_id, name, kind, sort_order in STATION_SEEDS
            ]
        )
        await session.commit()

    yield engine
    await engine.dispose()


@pytest.fixture
def db_factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@pytest.fixture(autouse=True)
def _reset_state():
    participant_router.restore_rate_limiter.clear()
    auth_router.login_rate_limiter.clear()
    settings.schedule_upload_dir.mkdir(parents=True, exist_ok=True)
    yield
    for item in settings.schedule_upload_dir.glob("*"):
        if item.is_file():
            item.unlink(missing_ok=True)


@pytest.fixture
async def client(db_factory):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async def _override_get_db():
        async with db_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


@pytest.fixture
async def admin_client(db_factory):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async def _override_get_db():
        async with db_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.post(
            "/api/admin/login",
            json={"username": "admin", "password": "AdminPass123!"},
        )
        assert response.status_code == 200, response.text
        yield http
    app.dependency_overrides.clear()


@pytest.fixture
async def teacher_client(db_factory):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async def _override_get_db():
        async with db_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.post(
            "/api/admin/login",
            json={"username": "teacher", "password": "TeacherPass123!"},
        )
        assert response.status_code == 200, response.text
        yield http
    app.dependency_overrides.clear()


@pytest.fixture
async def active_session(db_factory):
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    async with db_factory() as session:
        event_session = models.EventSession(
            event_date=now.date(),
            session_code="SESS23",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=5),
        )
        session.add(event_session)
        await session.commit()
        return {
            "id": event_session.id,
            "session_code": event_session.session_code,
        }
