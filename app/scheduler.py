from __future__ import annotations

import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings
from app.db import async_session_factory
from app.services.cleanup import run_cleanup

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None


async def _scheduled_cleanup() -> None:
    try:
        async with async_session_factory() as db:
            stats = await run_cleanup(db)
        logger.info("Scheduled cleanup finished: %s", stats.as_dict())
    except Exception:  # pragma: no cover - защита фоновой задачи
        logger.exception("Scheduled cleanup failed")


def start_scheduler() -> AsyncIOScheduler | None:
    global _scheduler
    if not settings.cleanup_enabled:
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    scheduler.add_job(
        _scheduled_cleanup,
        CronTrigger(
            hour="*",
            minute=settings.cleanup_cron_minute,
            timezone=settings.timezone,
        ),
        id="cleanup",
        name="Hourly cleanup",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "Cleanup scheduler started (minute=%s, timezone=%s)",
        settings.cleanup_cron_minute,
        settings.timezone,
    )
    return scheduler


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        if _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None
