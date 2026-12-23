from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParticipantInitRequest(RequestModel):
    session_code: str = Field(min_length=6, max_length=6)

    @field_validator("session_code", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class ParticipantRestoreRequest(RequestModel):
    ticket_code: str = Field(min_length=6, max_length=6)

    @field_validator("ticket_code", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class RedeemRequest(RequestModel):
    station_code: str = Field(min_length=1, max_length=64)

    @field_validator("station_code", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class EventRequest(RequestModel):
    kind: Literal["vk_click", "max_click"]

    @field_validator("kind", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value


class ParticipantProgressResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    participant_id: UUID
    ticket_code: str
    visited: list[int]
    total: int
    all_done: bool


class RedeemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str = "ok"
    station_id: int
    station_name: str | None = None


class EventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str
    kind: str
    station_id: int
    station_name: str
    visit_recorded: bool


# ---------------------------------------------------------------------------
# Admin: sessions
# ---------------------------------------------------------------------------


class SessionCreateRequest(RequestModel):
    event_date: date
    starts_at: datetime
    ends_at: datetime
    session_code: str | None = Field(default=None, min_length=6, max_length=6)

    @field_validator("session_code", mode="before")
    @classmethod
    def _normalize_session_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class SessionUpdateRequest(RequestModel):
    event_date: date | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    session_code: str | None = Field(default=None, min_length=6, max_length=6)

    @field_validator("session_code", mode="before")
    @classmethod
    def _normalize_session_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_update(self) -> "SessionUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Нужно передать хотя бы одно поле.")
        for field_name in ("event_date", "starts_at", "ends_at", "session_code"):
            if (
                field_name in self.model_fields_set
                and getattr(self, field_name) is None
            ):
                raise ValueError(f"Поле {field_name} не может быть null.")
        return self


class EventSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_date: date
    session_code: str
    starts_at: datetime
    ends_at: datetime
    created_at: datetime


class SessionSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_date: date
    session_code: str
    starts_at: datetime
    ends_at: datetime
    registered: int
    started: int
    all_done: int


class SessionOperationResponse(BaseModel):
    status: str
    archived: int | None = None


# ---------------------------------------------------------------------------
# Admin: dashboard
# ---------------------------------------------------------------------------


class FunnelResponse(BaseModel):
    reached_1: int
    reached_2: int
    reached_3: int
    reached_4: int
    reached_5: int


class StationMetricResponse(BaseModel):
    station_id: int
    station_name: str
    kind: str
    redeemed_count: int


class DashboardResponse(BaseModel):
    session: SessionSummaryResponse
    registered: int
    started: int
    all_done: int
    conversion: float
    stations: list[StationMetricResponse]
    funnel: FunnelResponse
    sessions: list[SessionSummaryResponse]


# ---------------------------------------------------------------------------
# Admin: station codes
# ---------------------------------------------------------------------------


class StationCodeCreateRequest(RequestModel):
    station_id: int = Field(ge=1)


class StationCodeResponse(BaseModel):
    id: UUID
    station_id: int
    station_name: str
    code: str
    created_by: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    status: Literal["active", "expired", "revoked"]
    qr_url: str
    station_url: str


# ---------------------------------------------------------------------------
# Admin: programs
# ---------------------------------------------------------------------------

DirectionCode = Literal["economics", "service_law", "it"]


class EducationOption(BaseModel):
    duration: str | None = Field(default=None, max_length=100)
    budget: int | None = Field(default=None, ge=0)
    paid: int | None = Field(default=None, ge=0)


class ProgramCreateRequest(RequestModel):
    direction_code: DirectionCode
    program_code: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=500)
    qualification: str = Field(min_length=1, max_length=500)
    additional_professions: str | None = Field(default=None, max_length=1000)
    after_9: EducationOption | None = None
    after_11: EducationOption | None = None
    tuition_cost: int | None = Field(default=None, ge=0)
    sort_order: int = Field(default=0, ge=0, le=10000)
    is_active: bool = True

    @field_validator("program_code", "title", "qualification", mode="before")
    @classmethod
    def _strip_required_strings(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ProgramUpdateRequest(RequestModel):
    direction_code: DirectionCode | None = None
    program_code: str | None = Field(default=None, min_length=1, max_length=32)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    qualification: str | None = Field(default=None, min_length=1, max_length=500)
    additional_professions: str | None = Field(default=None, max_length=1000)
    after_9: EducationOption | None = None
    after_11: EducationOption | None = None
    tuition_cost: int | None = Field(default=None, ge=0)
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None

    @field_validator("program_code", "title", "qualification", mode="before")
    @classmethod
    def _strip_required_strings(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_update(self) -> "ProgramUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Нужно передать хотя бы одно поле.")
        for field_name in (
            "direction_code",
            "program_code",
            "title",
            "qualification",
            "sort_order",
            "is_active",
        ):
            if (
                field_name in self.model_fields_set
                and getattr(self, field_name) is None
            ):
                raise ValueError(f"Поле {field_name} не может быть null.")
        return self


class ProgramResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    direction_code: str
    program_code: str
    title: str
    qualification: str
    additional_professions: str | None
    after_9: EducationOption | None
    after_11: EducationOption | None
    tuition_cost: int | None
    sort_order: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Admin: participants
# ---------------------------------------------------------------------------


class AdminParticipantResponse(BaseModel):
    id: UUID
    ticket_code: str
    created_at: datetime
    last_seen_at: datetime
    reset_at: datetime | None
    archived_at: datetime | None
    stations_passed: int
    all_done: bool


class AdminParticipantsResponse(BaseModel):
    items: list[AdminParticipantResponse]
    total: int
    limit: int


class ResetParticipantResponse(BaseModel):
    participant_id: UUID
    ticket_code: str
    reset_at: datetime
    stations_passed: int = 0


class ImportParticipantsResponse(BaseModel):
    received: int
    inserted: int
    skipped_conflicts: int
    invalid: int


# ---------------------------------------------------------------------------
# Admin: schedule
# ---------------------------------------------------------------------------


class ScheduleImageResponse(BaseModel):
    id: UUID
    original_name: str
    is_active: bool
    uploaded_by: str
    uploaded_at: datetime
    image_url: str
    download_url: str | None = None
