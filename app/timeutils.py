from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.config import settings


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def localize_input(value: datetime) -> datetime:
    """Interpret a naive datetime as the event timezone and convert to UTC."""
    if value.tzinfo is None:
        tz = ZoneInfo(settings.timezone)
        return value.replace(tzinfo=tz).astimezone(timezone.utc)
    return value.astimezone(timezone.utc)


def to_local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    utc_value = ensure_utc(value)
    return utc_value.astimezone(ZoneInfo(settings.timezone))


def format_local(value: datetime | None, fmt: str = "%d.%m.%Y %H:%M") -> str:
    if value is None:
        return "—"
    local_value = to_local(value)
    assert local_value is not None
    return local_value.strftime(fmt)


def excel_local(value: datetime | None) -> datetime | None:
    """Naive local datetime for openpyxl (Excel does not support tzinfo)."""
    if value is None:
        return None
    local_value = to_local(value)
    assert local_value is not None
    return local_value.replace(tzinfo=None, microsecond=0)
