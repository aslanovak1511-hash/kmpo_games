from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.errors import ApiError
from app.services.cleanup import run_cleanup

router = APIRouter(tags=["cron"])


@router.post("/api/cron/cleanup")
async def cron_cleanup(
    authorization: Annotated[str | None, Header()] = None,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Run all cleanup rules. Protected by Bearer CRON_SECRET."""
    expected = f"Bearer {settings.cron_secret}"
    if not authorization or not secrets.compare_digest(authorization, expected):
        raise ApiError(401, "cron_unauthorized", "Неверный CRON_SECRET.")

    stats = await run_cleanup(db)
    return {"status": "ok", "stats": stats.as_dict()}
