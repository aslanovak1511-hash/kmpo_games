from __future__ import annotations

import asyncio
import logging
import os
import uuid
from io import BytesIO
from pathlib import PurePosixPath

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import ScheduleImage, utcnow

logger = logging.getLogger(__name__)

_ALLOWED_FORMATS = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "WEBP": ".webp",
}
_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


class ScheduleError(Exception):
    """Base error for schedule image operations."""


class ScheduleNotFoundError(ScheduleError):
    pass


class ActiveScheduleDeleteError(ScheduleError):
    pass


class InvalidScheduleImageError(ScheduleError):
    pass


class ScheduleTooLargeError(ScheduleError):
    pass


def _safe_original_name(value: str | None) -> str:
    normalized = (value or "").replace("\\", "/")
    name = PurePosixPath(normalized).name.strip()
    if not name:
        name = "schedule"
    return name[:255]


def _safe_filename(value: str) -> str:
    if (
        not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
        or PurePosixPath(value).name != value
    ):
        raise ScheduleError("Некорректное имя файла расписания.")
    return value


def _detect_image_format(content: bytes) -> str:
    try:
        with Image.open(BytesIO(content)) as image:
            image.verify()
        with Image.open(BytesIO(content)) as image:
            image_format = image.format
            width, height = image.size
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise InvalidScheduleImageError(
            "Файл не является корректным изображением PNG, JPG или WEBP."
        ) from exc

    if not image_format or image_format.upper() not in _ALLOWED_FORMATS:
        raise InvalidScheduleImageError(
            "Допустимые форматы изображения: PNG, JPG, WEBP."
        )
    if width <= 0 or height <= 0:
        raise InvalidScheduleImageError("Некорректный размер изображения.")
    return image_format.upper()


def _write_file_sync(directory, filename: str, content: bytes) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f".{filename}.tmp"
    try:
        temporary.write_bytes(content)
        os.replace(temporary, directory / filename)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _unlink_sync(path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Не удалось удалить файл расписания %s", path)


async def upload_schedule_image(
    db: AsyncSession,
    *,
    content: bytes,
    original_name: str | None,
    uploaded_by: str,
) -> ScheduleImage:
    """Validate and save a new active schedule image, deactivating the old one."""
    if not content:
        raise InvalidScheduleImageError("Файл пустой.")
    if len(content) > settings.max_schedule_size_bytes:
        raise ScheduleTooLargeError(
            f"Файл больше {settings.max_schedule_size_mb} МБ."
        )

    image_format = _detect_image_format(content)
    extension = _ALLOWED_FORMATS[image_format]
    safe_original = _safe_original_name(original_name)
    if not safe_original.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        safe_original = f"{safe_original}{extension}"

    directory = settings.schedule_upload_dir
    new_filename = f"{uuid.uuid4().hex}{extension}"
    await asyncio.to_thread(
        _write_file_sync, directory, new_filename, content
    )

    try:
        async with db.begin():
            await db.execute(
                update(ScheduleImage)
                .where(ScheduleImage.is_active.is_(True))
                .values(is_active=False)
            )
            image = ScheduleImage(
                id=uuid.uuid4(),
                filename=new_filename,
                original_name=safe_original,
                is_active=True,
                uploaded_by=uploaded_by,
                uploaded_at=utcnow(),
            )
            db.add(image)
            await db.flush()
            return image
    except Exception:
        await asyncio.to_thread(_unlink_sync, directory / new_filename)
        raise


async def delete_schedule_image(
    db: AsyncSession,
    *,
    image_id: uuid.UUID,
) -> ScheduleImage:
    """Delete an inactive schedule image and its file."""
    filename: str
    original_name: str
    async with db.begin():
        image = await db.get(ScheduleImage, image_id)
        if image is None:
            raise ScheduleNotFoundError("Изображение расписания не найдено.")
        if image.is_active:
            raise ActiveScheduleDeleteError(
                "Нельзя удалить активное изображение расписания."
            )
        filename = _safe_filename(image.filename)
        original_name = image.original_name
        await db.delete(image)

    # Файл удаляется после успешного коммита; при ошибке удаления запись уже
    # удалена, а файл будет виден только как «сирота» на диске.
    await asyncio.to_thread(
        _unlink_sync, settings.schedule_upload_dir / filename
    )
    return ScheduleImage(
        id=image_id,
        filename=filename,
        original_name=original_name,
        is_active=False,
        uploaded_by="",
        uploaded_at=utcnow(),
    )


async def list_schedule_images(db: AsyncSession) -> list[ScheduleImage]:
    statement = (
        select(ScheduleImage)
        .order_by(ScheduleImage.uploaded_at.desc())
        .limit(100)
    )
    return list((await db.execute(statement)).scalars().all())


async def get_active_schedule_image(db: AsyncSession) -> ScheduleImage | None:
    statement = (
        select(ScheduleImage)
        .where(ScheduleImage.is_active.is_(True))
        .order_by(ScheduleImage.uploaded_at.desc())
        .limit(1)
    )
    return (await db.execute(statement)).scalar_one_or_none()


async def get_schedule_image(
    db: AsyncSession,
    image_id: uuid.UUID,
) -> ScheduleImage | None:
    return await db.get(ScheduleImage, image_id)


def schedule_file_path(image: ScheduleImage):
    filename = _safe_filename(image.filename)
    return settings.schedule_upload_dir / filename


def schedule_media_type(image: ScheduleImage) -> str:
    suffix = PurePosixPath(image.filename).suffix.lower()
    return _MEDIA_TYPES.get(suffix, "application/octet-stream")
