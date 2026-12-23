from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.errors import ApiError, api_error_handler
from app.routers import (
    admin_api,
    auth_api,
    cron,
    pages,
    participant,
    station,
)
from app.scheduler import shutdown_scheduler, start_scheduler

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_application: FastAPI):
    settings.schedule_upload_dir.mkdir(parents=True, exist_ok=True)
    start_scheduler()
    try:
        yield
    finally:
        shutdown_scheduler()


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    application.add_exception_handler(ApiError, api_error_handler)
    application.mount(
        "/static",
        StaticFiles(directory=STATIC_DIR),
        name="static",
    )
    application.include_router(participant.router)
    application.include_router(station.router)
    application.include_router(auth_api.router)
    application.include_router(admin_api.router)
    application.include_router(cron.router)
    application.include_router(pages.router)

    @application.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()
