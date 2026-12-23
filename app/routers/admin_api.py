from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, require_admin, require_staff
from app.config import settings
from app.db import get_db
from app.errors import ApiError
from app.models import EventSession, Program, ScheduleImage, Station, StationCode
from app.schemas import (
    AdminParticipantResponse,
    AdminParticipantsResponse,
    DashboardResponse,
    EventSessionResponse,
    ImportParticipantsResponse,
    ParticipantInitRequest,
    ProgramCreateRequest,
    ProgramResponse,
    ProgramUpdateRequest,
    ResetParticipantResponse,
    ScheduleImageResponse,
    SessionCreateRequest,
    SessionOperationResponse,
    SessionSummaryResponse,
    SessionUpdateRequest,
    StationCodeCreateRequest,
    StationCodeResponse,
)
from app.services import admin_ops
from app.services.codes import (
    CodeGenerationError,
    StationNotFoundError,
    StationUnavailableError,
    create_station_code,
)
from app.services.dashboard import get_dashboard, list_session_summaries
from app.services.export import build_export
from app.services.schedule import (
    ActiveScheduleDeleteError,
    InvalidScheduleImageError,
    ScheduleError,
    ScheduleNotFoundError,
    ScheduleTooLargeError,
    delete_schedule_image,
    get_active_schedule_image,
    get_schedule_image,
    list_schedule_images,
    schedule_file_path,
    schedule_media_type,
    upload_schedule_image,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _ensure_utc(value).isoformat()


def _session_summary(session: EventSession, stats: dict | None = None) -> SessionSummaryResponse:
    data = {
        "id": session.id,
        "event_date": session.event_date,
        "session_code": session.session_code,
        "starts_at": session.starts_at,
        "ends_at": session.ends_at,
        "registered": (stats or {}).get("registered", 0),
        "started": (stats or {}).get("started", 0),
        "all_done": (stats or {}).get("all_done", 0),
    }
    return SessionSummaryResponse.model_validate(data)


def _station_code_status(code_row: StationCode, now: datetime) -> str:
    if code_row.revoked_at is not None:
        return "revoked"
    if _ensure_utc(code_row.expires_at) <= now:
        return "expired"
    return "active"


def _station_code_response(
    code_row: StationCode,
    station_name: str,
    now: datetime,
) -> StationCodeResponse:
    base = settings.app_base_url.rstrip("/")
    station_url = f"{base}/s/{code_row.code}"
    return StationCodeResponse(
        id=code_row.id,
        station_id=code_row.station_id,
        station_name=station_name,
        code=code_row.code,
        created_by=code_row.created_by,
        created_at=code_row.created_at,
        expires_at=code_row.expires_at,
        revoked_at=code_row.revoked_at,
        status=_station_code_status(code_row, now),
        qr_url=f"/api/admin/station-codes/{code_row.id}/qr.png",
        station_url=station_url,
    )


def _program_payload(payload: ProgramCreateRequest | ProgramUpdateRequest) -> dict:
    return payload.model_dump(exclude_unset=True)


def _schedule_response(image: ScheduleImage) -> ScheduleImageResponse:
    version = int(image.uploaded_at.timestamp()) if image.uploaded_at else 0
    return ScheduleImageResponse(
        id=image.id,
        original_name=image.original_name,
        is_active=image.is_active,
        uploaded_by=image.uploaded_by,
        uploaded_at=image.uploaded_at,
        image_url=f"/schedule/image/{image.id}?v={version}",
        download_url=(
            "/api/schedule/download" if image.is_active else None
        ),
    )


# ---------------------------------------------------------------------------
# Dashboard and export
# ---------------------------------------------------------------------------


@router.get("/dashboard", response_model=DashboardResponse)
async def dashboard(
    session_id: uuid.UUID | None = Query(default=None),
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> DashboardResponse:
    sessions = await list_session_summaries(db)
    if session_id is None:
        if not sessions:
            raise ApiError(
                404,
                "session_not_found",
                "Сессий пока нет. Создайте первую сессию.",
            )
        session_id = sessions[0]["id"]

    data = await get_dashboard(db, session_id=session_id)
    if data is None:
        raise ApiError(404, "session_not_found", "Сессия не найдена.")
    return DashboardResponse.model_validate(data)


@router.get("/export")
async def export_session(
    session_id: uuid.UUID = Query(...),
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    built = await build_export(db, session_id=session_id)
    if built is None:
        raise ApiError(404, "session_not_found", "Сессия не найдена.")
    content, filename = built

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    return StreamingResponse(
        iter([content]),
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


@router.post(
    "/sessions",
    response_model=EventSessionResponse,
    status_code=201,
)
async def create_session(
    payload: SessionCreateRequest,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> EventSessionResponse:
    try:
        session = await admin_ops.create_event_session(
            db,
            event_date=payload.event_date,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            session_code=payload.session_code,
        )
    except admin_ops.InvalidSessionCodeError as exc:
        raise ApiError(400, "invalid_session_code", str(exc)) from exc
    except admin_ops.SessionCodeConflictError as exc:
        raise ApiError(409, "session_code_conflict", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "invalid_period", str(exc)) from exc
    return EventSessionResponse.model_validate(session)


@router.get("/sessions", response_model=list[SessionSummaryResponse])
async def sessions_list(
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[SessionSummaryResponse]:
    return [
        SessionSummaryResponse.model_validate(item)
        for item in await list_session_summaries(db)
    ]


@router.patch(
    "/sessions/{session_id}",
    response_model=EventSessionResponse,
)
async def update_session(
    session_id: uuid.UUID,
    payload: SessionUpdateRequest,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> EventSessionResponse:
    try:
        session = await admin_ops.update_event_session(
            db,
            session_id=session_id,
            changes=_program_payload(payload),
        )
    except admin_ops.SessionNotFoundError as exc:
        raise ApiError(404, "session_not_found", str(exc)) from exc
    except admin_ops.InvalidSessionCodeError as exc:
        raise ApiError(400, "invalid_session_code", str(exc)) from exc
    except admin_ops.SessionCodeConflictError as exc:
        raise ApiError(409, "session_code_conflict", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "invalid_period", str(exc)) from exc
    return EventSessionResponse.model_validate(session)


@router.delete(
    "/sessions/{session_id}",
    response_model=SessionOperationResponse,
)
async def delete_session(
    session_id: uuid.UUID,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> SessionOperationResponse:
    try:
        await admin_ops.delete_event_session(db, session_id=session_id)
    except admin_ops.SessionNotFoundError as exc:
        raise ApiError(404, "session_not_found", str(exc)) from exc
    except admin_ops.SessionHasAllDoneError as exc:
        raise ApiError(409, "session_has_all_done", str(exc)) from exc
    return SessionOperationResponse(status="deleted")


@router.post(
    "/sessions/{session_id}/cleanup",
    response_model=SessionOperationResponse,
)
async def cleanup_session(
    session_id: uuid.UUID,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> SessionOperationResponse:
    try:
        archived = await admin_ops.cleanup_event_session(
            db, session_id=session_id
        )
    except admin_ops.SessionNotFoundError as exc:
        raise ApiError(404, "session_not_found", str(exc)) from exc
    return SessionOperationResponse(status="ok", archived=archived)


# ---------------------------------------------------------------------------
# Participants
# ---------------------------------------------------------------------------


@router.get("/participants", response_model=AdminParticipantsResponse)
async def participants_list(
    session_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=True),
    q: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=500, ge=1, le=5000),
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminParticipantsResponse:
    data = await admin_ops.list_participants(
        db,
        session_id=session_id,
        include_archived=include_archived,
        query=q,
        limit=limit,
    )
    return AdminParticipantsResponse.model_validate(data)


@router.post(
    "/participants/{participant_id}/reset",
    response_model=ResetParticipantResponse,
)
async def reset_participant(
    participant_id: uuid.UUID,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ResetParticipantResponse:
    try:
        participant = await admin_ops.reset_participant_progress(
            db, participant_id=participant_id
        )
    except admin_ops.ParticipantNotFoundError as exc:
        raise ApiError(404, "participant_not_found", str(exc)) from exc
    return ResetParticipantResponse(
        participant_id=participant.id,
        ticket_code=participant.ticket_code,
        reset_at=participant.reset_at or datetime.now(timezone.utc),
    )


@router.delete(
    "/participants/{participant_id}",
    response_model=SessionOperationResponse,
)
async def delete_participant(
    participant_id: uuid.UUID,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> SessionOperationResponse:
    try:
        await admin_ops.delete_archived_participant(
            db, participant_id=participant_id
        )
    except admin_ops.ParticipantNotFoundError as exc:
        raise ApiError(404, "participant_not_found", str(exc)) from exc
    except admin_ops.ParticipantNotArchivedError as exc:
        raise ApiError(409, "participant_not_archived", str(exc)) from exc
    return SessionOperationResponse(status="deleted")


@router.post(
    "/participants/import",
    response_model=ImportParticipantsResponse,
)
async def import_participants(
    session_id: uuid.UUID = Query(...),
    file: UploadFile = File(...),
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ImportParticipantsResponse:
    """Import ticket codes from the first column of an Excel file.

    Only the ticket_code column is read. Extra columns are ignored, so the
    format cannot be used to smuggle personal data into the database.
    """
    from io import BytesIO

    from openpyxl import load_workbook

    content = await file.read()
    if not content:
        raise ApiError(400, "empty_file", "Файл пустой.")
    if len(content) > 5 * 1024 * 1024:
        raise ApiError(413, "file_too_large", "Файл больше 5 МБ.")

    try:
        workbook = load_workbook(
            BytesIO(content),
            read_only=True,
            data_only=True,
        )
        worksheet = workbook.worksheets[0]
        ticket_codes: list[str] = []
        for row_index, row in enumerate(worksheet.iter_rows(values_only=True)):
            if row_index == 0 or not row:
                continue
            value = row[0]
            if value is not None:
                ticket_codes.append(str(value))
        workbook.close()
    except Exception as exc:
        raise ApiError(
            400,
            "invalid_excel",
            "Не удалось прочитать Excel-файл.",
        ) from exc

    try:
        stats = await admin_ops.import_participants(
            db,
            session_id=session_id,
            ticket_codes=ticket_codes,
        )
    except admin_ops.SessionNotFoundError as exc:
        raise ApiError(404, "session_not_found", str(exc)) from exc
    return ImportParticipantsResponse(**stats)


# ---------------------------------------------------------------------------
# Station codes
# ---------------------------------------------------------------------------


async def _station_names(db: AsyncSession, station_ids: set[int]) -> dict[int, str]:
    if not station_ids:
        return {}
    rows = await db.execute(
        select(Station.id, Station.name).where(Station.id.in_(station_ids))
    )
    return {int(row[0]): row[1] for row in rows.all()}


@router.get("/station-codes", response_model=list[StationCodeResponse])
async def station_codes_available(
    station_id: int | None = Query(default=None),
    user: AuthUser = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> list[StationCodeResponse]:
    now = datetime.now(timezone.utc)
    allowed_ids = (
        None if user.is_admin else settings.teacher_station_id_set
    )
    statement = (
        select(StationCode, Station.name, Station.id)
        .join(Station, Station.id == StationCode.station_id)
        .where(
            StationCode.revoked_at.is_(None),
            StationCode.expires_at > now,
        )
        .order_by(StationCode.created_at.desc())
        .limit(200)
    )
    if station_id is not None:
        statement = statement.where(StationCode.station_id == station_id)
    if allowed_ids is not None:
        statement = statement.where(StationCode.station_id.in_(allowed_ids))

    rows = (await db.execute(statement)).all()
    return [
        _station_code_response(code_row, station_name, now)
        for code_row, station_name, _station in rows
    ]


@router.post(
    "/station-codes",
    response_model=StationCodeResponse,
    status_code=201,
)
async def create_station_code_endpoint(
    payload: StationCodeCreateRequest,
    user: AuthUser = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> StationCodeResponse:
    if (
        not user.is_admin
        and payload.station_id not in settings.teacher_station_id_set
    ):
        raise ApiError(
            403,
            "station_access_denied",
            "Эта станция не относится к вашим станциям.",
        )

    try:
        issue = await create_station_code(
            db,
            station_id=payload.station_id,
            created_by=user.login,
        )
    except StationNotFoundError as exc:
        raise ApiError(404, "station_not_found", str(exc)) from exc
    except StationUnavailableError as exc:
        raise ApiError(409, "station_unavailable", str(exc)) from exc
    except CodeGenerationError as exc:
        raise ApiError(503, "code_generation_failed", str(exc)) from exc

    now = datetime.now(timezone.utc)
    code_row = await db.get(StationCode, issue.id)
    if code_row is None:  # pragma: no cover - защита от неожиданного состояния
        raise ApiError(500, "code_creation_failed", "Код не был сохранён.")
    return _station_code_response(code_row, issue.station_name, now)


@router.post(
    "/station-codes/{code_id}/revoke",
    response_model=StationCodeResponse,
)
async def revoke_station_code_endpoint(
    code_id: uuid.UUID,
    user: AuthUser = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> StationCodeResponse:
    allowed_ids = None if user.is_admin else settings.teacher_station_id_set
    try:
        code_row = await admin_ops.revoke_station_code(
            db,
            code_id=code_id,
            allowed_station_ids=allowed_ids,
        )
    except admin_ops.StationCodeNotFoundError as exc:
        raise ApiError(404, "station_code_not_found", str(exc)) from exc
    except admin_ops.StationCodeAccessDeniedError as exc:
        raise ApiError(403, "station_access_denied", str(exc)) from exc

    station = await db.get(Station, code_row.station_id)
    return _station_code_response(
        code_row,
        station.name if station else "Станция",
        datetime.now(timezone.utc),
    )


@router.get("/station-codes/{code_id}/qr.png")
async def station_code_qr(
    code_id: uuid.UUID,
    size: int = Query(default=480, ge=120, le=1400),
    user: AuthUser = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> Response:
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M

    code_row = await db.get(StationCode, code_id)
    if code_row is None:
        raise ApiError(404, "station_code_not_found", "Код станции не найден.")
    if (
        not user.is_admin
        and code_row.station_id not in settings.teacher_station_id_set
    ):
        raise ApiError(403, "station_access_denied", "Станция недоступна.")

    target_url = f"{settings.app_base_url.rstrip('/')}/s/{code_row.code}"
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    from io import BytesIO

    image = qr.make_image(fill_color="#002B5B", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="station-qr.png"',
        },
    )


# ---------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------


@router.get("/programs", response_model=list[ProgramResponse])
async def programs_list(
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[ProgramResponse]:
    programs = await admin_ops.list_programs(db)
    return [ProgramResponse.model_validate(item) for item in programs]


@router.post(
    "/programs",
    response_model=ProgramResponse,
    status_code=201,
)
async def create_program(
    payload: ProgramCreateRequest,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ProgramResponse:
    data = payload.model_dump()
    for key in ("after_9", "after_11"):
        if data.get(key) is not None:
            data[key] = data[key].model_dump() if hasattr(
                data[key], "model_dump"
            ) else data[key]
    try:
        program = await admin_ops.create_program(db, data=data)
    except admin_ops.ProgramConflictError as exc:
        raise ApiError(409, "program_conflict", str(exc)) from exc
    return ProgramResponse.model_validate(program)


@router.patch("/programs/{program_id}", response_model=ProgramResponse)
async def update_program(
    program_id: uuid.UUID,
    payload: ProgramUpdateRequest,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ProgramResponse:
    changes = payload.model_dump(exclude_unset=True)
    try:
        program = await admin_ops.update_program(
            db, program_id=program_id, changes=changes
        )
    except admin_ops.ProgramNotFoundError as exc:
        raise ApiError(404, "program_not_found", str(exc)) from exc
    except admin_ops.ProgramConflictError as exc:
        raise ApiError(409, "program_conflict", str(exc)) from exc
    return ProgramResponse.model_validate(program)


@router.delete(
    "/programs/{program_id}",
    response_model=SessionOperationResponse,
)
async def delete_program(
    program_id: uuid.UUID,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> SessionOperationResponse:
    try:
        await admin_ops.delete_program(db, program_id=program_id)
    except admin_ops.ProgramNotFoundError as exc:
        raise ApiError(404, "program_not_found", str(exc)) from exc
    return SessionOperationResponse(status="deleted")


# ---------------------------------------------------------------------------
# Schedule images
# ---------------------------------------------------------------------------


@router.get("/schedule", response_model=list[ScheduleImageResponse])
async def schedule_list(
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[ScheduleImageResponse]:
    images = await list_schedule_images(db)
    return [_schedule_response(image) for image in images]


@router.post("/schedule/upload", response_model=ScheduleImageResponse)
async def schedule_upload(
    file: UploadFile = File(...),
    user: AuthUser = Depends(require_staff),
    db: AsyncSession = Depends(get_db),
) -> ScheduleImageResponse:
    if not user.is_admin:
        raise ApiError(403, "admin_required", "Доступно только администратору.")

    content = await file.read(settings.max_schedule_size_bytes + 1)
    try:
        image = await upload_schedule_image(
            db,
            content=content,
            original_name=file.filename,
            uploaded_by=user.login,
        )
    except ScheduleTooLargeError as exc:
        raise ApiError(413, "file_too_large", str(exc)) from exc
    except InvalidScheduleImageError as exc:
        raise ApiError(400, "invalid_image", str(exc)) from exc
    except ScheduleError as exc:
        raise ApiError(400, "schedule_error", str(exc)) from exc
    return _schedule_response(image)


@router.delete(
    "/schedule/{image_id}",
    response_model=SessionOperationResponse,
)
async def schedule_delete(
    image_id: uuid.UUID,
    user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> SessionOperationResponse:
    del user
    try:
        await delete_schedule_image(db, image_id=image_id)
    except ScheduleNotFoundError as exc:
        raise ApiError(404, "schedule_not_found", str(exc)) from exc
    except ActiveScheduleDeleteError as exc:
        raise ApiError(409, "active_schedule_image", str(exc)) from exc
    return SessionOperationResponse(status="deleted")


@router.get("/schedule/{image_id}/file")
async def schedule_image_file(
    image_id: uuid.UUID,
    _user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    image = await get_schedule_image(db, image_id)
    if image is None:
        raise ApiError(404, "schedule_not_found", "Изображение не найдено.")
    path = schedule_file_path(image)
    if not path.is_file():
        raise ApiError(404, "file_not_found", "Файл изображения отсутствует.")
    return FileResponse(
        path=path,
        media_type=schedule_media_type(image),
        headers={"Cache-Control": "private, max-age=3600"},
    )


