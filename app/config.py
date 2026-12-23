from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "День открытых дверей"
    app_env: Literal["development", "test", "production"] = "development"
    app_base_url: str = "http://localhost:8000"
    timezone: str = "Europe/Moscow"

    # Database
    database_url: str

    # Admin panel auth
    jwt_secret: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    jwt_ttl_minutes: int = Field(default=720, ge=5, le=10080)
    jwt_cookie_name: str = "college_event_auth"
    cookie_secure: bool = False

    # Cleanup endpoint and scheduler
    cron_secret: str = Field(min_length=32)
    cleanup_enabled: bool = True
    cleanup_cron_minute: int = Field(default=5, ge=0, le=59)

    # Pre-provisioned accounts. There is no public registration.
    admin_login: str = Field(min_length=1)
    admin_password: str = Field(min_length=8)
    teacher_login: str = Field(min_length=1)
    teacher_password: str = Field(min_length=8)
    # «Свои станции» преподавателя: ID QR-станций через запятую.
    teacher_station_ids: str = "1,2,3"

    # Optional Yandex Metrika counter
    yandex_metrika_id: str = ""

    # Schedule image uploads
    schedule_upload_dir: Path = Path("storage/schedule")
    max_schedule_size_mb: int = Field(default=10, ge=1, le=100)

    # Business rules
    station_code_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    restore_rate_limit_per_minute: int = Field(default=10, ge=1, le=1000)

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        value = value.strip()
        if value.startswith("postgres://"):
            value = "postgresql+asyncpg://" + value.removeprefix("postgres://")
        elif value.startswith("postgresql://"):
            value = "postgresql+asyncpg://" + value.removeprefix("postgresql://")

        if not value.startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
            raise ValueError(
                "DATABASE_URL должен использовать postgresql+asyncpg:// "
                "(или sqlite+aiosqlite:// для тестов)."
            )
        return value

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except Exception as exc:  # ZoneInfoNotFoundError / ValueError
            raise ValueError(f"Неизвестный часовой пояс: {value}") from exc
        return value

    @field_validator("yandex_metrika_id")
    @classmethod
    def _normalize_metrika_id(cls, value: str) -> str:
        normalized = value.strip()
        if normalized and not normalized.isdigit():
            raise ValueError("YANDEX_METRIKA_ID должен быть числовым ID счётчика.")
        return normalized

    @field_validator("teacher_station_ids")
    @classmethod
    def _normalize_teacher_station_ids(cls, value: str) -> str:
        raw_parts = [part.strip() for part in value.split(",") if part.strip()]
        if not raw_parts:
            raise ValueError("TEACHER_STATION_IDS не может быть пустым.")
        try:
            ids = sorted({int(part) for part in raw_parts})
        except ValueError as exc:
            raise ValueError("TEACHER_STATION_IDS — ID станций через запятую.") from exc
        if any(station_id <= 0 for station_id in ids):
            raise ValueError("ID станции должен быть положительным.")
        return ",".join(str(station_id) for station_id in ids)

    @property
    def teacher_station_id_set(self) -> frozenset[int]:
        return frozenset(int(part) for part in self.teacher_station_ids.split(","))

    @model_validator(mode="after")
    def _validate_accounts_and_secrets(self) -> "Settings":
        if self.admin_login == self.teacher_login:
            raise ValueError("ADMIN_LOGIN и TEACHER_LOGIN должны различаться.")
        if self.admin_password == self.teacher_password:
            raise ValueError("Пароли администратора и преподавателя должны различаться.")
        if self.jwt_secret == self.cron_secret:
            raise ValueError("JWT_SECRET и CRON_SECRET должны различаться.")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def max_schedule_size_bytes(self) -> int:
        return self.max_schedule_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
