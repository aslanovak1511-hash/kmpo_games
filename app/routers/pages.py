from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    RedirectResponse,
    Response,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse

from app.auth import AuthUser, get_optional_user
from app.config import settings
from app.db import get_db
from app.models import (
    EventSession,
    Participant,
    Program,
    ScheduleImage,
    Station,
    StationCode,
    Visit,
)
from app.services import admin_ops
from app.services.dashboard import get_dashboard, list_session_summaries
from app.services.schedule import (
    get_active_schedule_image,
    get_schedule_image,
    schedule_file_path,
    schedule_media_type,
)
from app.templating import templates
from app.timeutils import ensure_utc, format_local, to_local

router = APIRouter(tags=["pages"])

DIRECTIONS: list[dict[str, Any]] = [
    {
        "code": "economics",
        "title": "Экономика и управление",
        "description": (
            "Работа с финансами и управленческими решениями. Студенты учатся "
            "анализировать процессы и отвечать за результат. Подготовка "
            "ориентирована на финансы, бухгалтерию и логистику."
        ),
    },
    {
        "code": "service_law",
        "title": "Сервис и право",
        "description": (
            "Работа с людьми, документами и правовыми нормами. Студенты "
            "осваивают администрирование процессов и основы законодательства. "
            "Подготовка востребована в правовой, сервисной и государственной "
            "сферах."
        ),
    },
    {
        "code": "it",
        "title": "Информационные технологии",
        "description": (
            "Работа с цифровыми системами организаций. Студенты осваивают "
            "администрирование и сопровождение IT-решений. Подготовка "
            "ориентирована на задачи бизнеса и государства."
        ),
    },
]


def _base_context(
    request: Request,
    user: AuthUser | None,
    **extra: Any,
) -> dict[str, Any]:
    context: dict[str, Any] = {
        "request": request,
        "app_name": settings.app_name,
        "current_user": user,
        "metrika_id": settings.yandex_metrika_id,
        "is_admin": bool(user and user.is_admin),
        "is_teacher": bool(user and not user.is_admin),
    }
    context.update(extra)
    return context


def _render(
    request: Request,
    template_name: str,
    *,
    user: AuthUser | None,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> HTMLResponse:
    response = templates.TemplateResponse(
        request=request,
        name=template_name,
        context=_base_context(request, user, **extra),
        status_code=status_code,
        headers=headers,
    )
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


def _page_redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def _safe_next(value: str | None) -> str:
    if not value:
        return ""
    if value.startswith("/") and not value.startswith("//"):
        return value
    return ""


def _active_schedule_context(image: ScheduleImage | None) -> dict[str, Any] | None:
    if image is None:
        return None
    version = int(ensure_utc(image.uploaded_at).timestamp())
    return {
        "id": image.id,
        "original_name": image.original_name,
        "image_url": f"/schedule/image/{image.id}?v={version}",
        "uploaded_at": image.uploaded_at,
        "uploaded_at_local": format_local(image.uploaded_at),
    }


# ---------------------------------------------------------------------------
# Public pages
# ---------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
async def home(
    request: Request,
    session_code: str | None = Query(default=None),
    ticket: str | None = Query(default=None),
    restore: bool = Query(default=False),
    user: AuthUser | None = Depends(get_optional_user),
) -> HTMLResponse:
    normalized_session = (session_code or "").strip().upper()
    normalized_ticket = (ticket or "").strip().upper()
    return _render(
        request,
        "index.html",
        user=user,
        session_code=normalized_session,
        prefilled_ticket=normalized_ticket,
        open_restore=restore or bool(normalized_ticket),
        directions=DIRECTIONS,
    )


@router.get("/route", response_class=HTMLResponse)
async def route_page(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    stations = list(
        (
            await db.execute(
                select(Station)
                .where(Station.is_active.is_(True))
                .order_by(Station.sort_order, Station.id)
            )
        ).scalars().all()
    )
    return _render(
        request,
        "route.html",
        user=user,
        stations=stations,
        total_stations=5,
        vk_url=(
            "https://vk.ru/college_ranepa"
            "?utm_source=event&utm_medium=qr&utm_campaign=open_day"
            "&utm_content=station4"
        ),
        max_url=(
            "https://max.ru/id7729050901_gos9"
            "?utm_source=event&utm_medium=qr&utm_campaign=open_day"
            "&utm_content=station5"
        ),
        review_url=(
            "https://yandex.ru/maps/-/CHCTjH5e"
            "?utm_source=event&utm_medium=qr&utm_campaign=open_day"
            "&utm_content=review"
        ),
        schedule_url="/schedule",
    )


@router.get("/block1", response_class=HTMLResponse)
async def block1(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    programs = list(
        (
            await db.execute(
                select(Program)
                .where(Program.is_active.is_(True))
                .order_by(Program.sort_order, Program.program_code)
            )
        ).scalars().all()
    )
    grouped: dict[str, list[Program]] = {item["code"]: [] for item in DIRECTIONS}
    for program in programs:
        grouped.setdefault(program.direction_code, []).append(program)

    sections = [
        {**direction, "programs": grouped.get(direction["code"], [])}
        for direction in DIRECTIONS
    ]
    return _render(
        request,
        "block1.html",
        user=user,
        sections=sections,
    )


@router.get("/schedule", response_class=HTMLResponse)
async def schedule_page(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    image = await get_active_schedule_image(db)
    return _render(
        request,
        "schedule.html",
        user=user,
        schedule_image=_active_schedule_context(image),
    )


@router.get("/schedule/image/{image_id}")
async def public_schedule_image(
    image_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    image = await get_schedule_image(db, image_id)
    if image is None or not image.is_active:
        return Response(status_code=404)
    path = schedule_file_path(image)
    if not path.is_file():
        return Response(status_code=404)
    return FileResponse(
        path=path,
        media_type=schedule_media_type(image),
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/api/schedule/download")
async def public_schedule_download(
    db: AsyncSession = Depends(get_db),
):
    image = await get_active_schedule_image(db)
    if image is None:
        return Response(status_code=404)
    path = schedule_file_path(image)
    if not path.is_file():
        return Response(status_code=404)

    safe_name = quote(image.original_name or "schedule")
    return FileResponse(
        path=path,
        media_type=schedule_media_type(image),
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{safe_name}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/participant/ticket-qr.png")
async def ticket_qr_png(
    ticket_code: str = Query(min_length=6, max_length=6),
    db: AsyncSession = Depends(get_db),
):
    """Return a PNG QR for an existing participant ticket code."""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M

    normalized = ticket_code.strip().upper()
    participant = await db.scalar(
        select(Participant.id).where(Participant.ticket_code == normalized)
    )
    if participant is None:
        return Response(status_code=404)

    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=12,
        border=3,
    )
    qr.add_data(normalized)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#002B5B", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": (
                f'attachment; filename="ticket-{normalized}.png"'
            ),
        },
    )


@router.get("/manifest.json")
async def web_manifest():
    manifest_path = Path(__file__).resolve().parent.parent / "static" / "manifest.json"
    return FileResponse(
        manifest_path,
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/sw.js")
async def service_worker():
    sw_path = Path(__file__).resolve().parent.parent / "static" / "js" / "sw.js"
    return FileResponse(
        sw_path,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
        },
    )


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    path = Path(__file__).resolve().parent.parent / "static" / "brand" / "favicon.png"
    return FileResponse(path, media_type="image/png")


# ---------------------------------------------------------------------------
# Admin pages
# ---------------------------------------------------------------------------


@router.get("/admin/login", response_class=HTMLResponse)
async def admin_login_page(
    request: Request,
    next: str | None = Query(default=None),
    user: AuthUser | None = Depends(get_optional_user),
) -> Response:
    if user is not None:
        return _page_redirect(user.landing_path)
    return _render(
        request,
        "admin/login.html",
        user=None,
        next_url=_safe_next(next),
    )


def _admin_only_page(
    request: Request,
    user: AuthUser | None,
) -> AuthUser | RedirectResponse:
    if user is None:
        next_url = quote(request.url.path, safe="/")
        if request.url.query:
            next_url += "%3F" + quote(request.url.query, safe="=&")
        return _page_redirect(f"/admin/login?next={next_url}")
    if not user.is_admin:
        return _page_redirect("/admin/station-codes")
    return user


async def _default_session(db: AsyncSession) -> EventSession | None:
    return await db.scalar(
        select(EventSession).order_by(
            EventSession.starts_at.desc(), EventSession.event_date.desc()
        ).limit(1)
    )


async def _session_by_query(
    db: AsyncSession,
    session_id: str | None,
) -> EventSession | None:
    if session_id:
        try:
            parsed = uuid.UUID(session_id)
        except ValueError:
            return await _default_session(db)
        session = await db.get(EventSession, parsed)
        if session is not None:
            return session
    return await _default_session(db)


@router.get("/admin", response_class=HTMLResponse)
async def admin_dashboard_page(
    request: Request,
    session_id: str | None = Query(default=None),
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    auth = _admin_only_page(request, user)
    if isinstance(auth, RedirectResponse):
        return auth

    sessions = await list_session_summaries(db)
    selected_id: uuid.UUID | None = None
    if session_id:
        try:
            selected_id = uuid.UUID(session_id)
        except ValueError:
            selected_id = None
    if selected_id is None and sessions:
        selected_id = sessions[0]["id"]

    dashboard = (
        await get_dashboard(db, session_id=selected_id)
        if selected_id is not None
        else None
    )
    return _render(
        request,
        "admin/dashboard.html",
        user=auth,
        active_nav="dashboard",
        dashboard=dashboard,
        sessions=sessions,
        selected_session_id=selected_id,
        format_local=format_local,
    )


@router.get("/admin/sessions", response_class=HTMLResponse)
async def admin_sessions_page(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    auth = _admin_only_page(request, user)
    if isinstance(auth, RedirectResponse):
        return auth
    sessions = await list_session_summaries(db)
    return _render(
        request,
        "admin/sessions.html",
        user=auth,
        active_nav="sessions",
        sessions=sessions,
        format_local=format_local,
        now=datetime.now(timezone.utc),
    )


@router.get("/admin/programs", response_class=HTMLResponse)
async def admin_programs_page(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    auth = _admin_only_page(request, user)
    if isinstance(auth, RedirectResponse):
        return auth
    programs = await admin_ops.list_programs(db)
    return _render(
        request,
        "admin/programs.html",
        user=auth,
        active_nav="programs",
        programs=programs,
        directions=DIRECTIONS,
    )


@router.get("/admin/participants", response_class=HTMLResponse)
async def admin_participants_page(
    request: Request,
    session_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    auth = _admin_only_page(request, user)
    if isinstance(auth, RedirectResponse):
        return auth

    sessions = await list_session_summaries(db)
    session = await _session_by_query(db, session_id)
    if session is None:
        return _render(
            request,
            "admin/participants.html",
            user=auth,
            active_nav="participants",
            sessions=sessions,
            session=None,
            participants=None,
            query=q or "",
            format_local=format_local,
        )

    data = await admin_ops.list_participants(
        db,
        session_id=session.id,
        include_archived=True,
        query=q,
        limit=500,
    )
    return _render(
        request,
        "admin/participants.html",
        user=auth,
        active_nav="participants",
        sessions=sessions,
        session=session,
        participants=data,
        query=q or "",
        format_local=format_local,
    )


@router.get("/admin/station-codes", response_class=HTMLResponse)
async def admin_station_codes_page(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if user is None:
        next_url = quote(request.url.path, safe="/")
        return _page_redirect(f"/admin/login?next={next_url}")

    allowed_ids = None if user.is_admin else settings.teacher_station_id_set
    stations_statement = select(Station).where(Station.is_active.is_(True)).order_by(
        Station.sort_order, Station.id
    )
    if allowed_ids is not None:
        stations_statement = stations_statement.where(Station.id.in_(allowed_ids))
    stations = list((await db.execute(stations_statement)).scalars().all())

    now = datetime.now(timezone.utc)
    codes_statement = (
        select(StationCode, Station.name)
        .join(Station, Station.id == StationCode.station_id)
        .where(
            StationCode.revoked_at.is_(None),
            StationCode.expires_at > now,
        )
        .order_by(StationCode.created_at.desc())
        .limit(200)
    )
    if allowed_ids is not None:
        codes_statement = codes_statement.where(
            StationCode.station_id.in_(allowed_ids)
        )
    code_rows = (await db.execute(codes_statement)).all()

    active_codes = []
    for code_row, station_name in code_rows:
        expires_local = to_local(code_row.expires_at)
        active_codes.append(
            {
                "id": code_row.id,
                "station_id": code_row.station_id,
                "station_name": station_name,
                "code": code_row.code,
                "expires_at": code_row.expires_at,
                "expires_local": format_local(code_row.expires_at, "%H:%M"),
                "created_by": code_row.created_by,
                "status": "active",
            }
        )

    return _render(
        request,
        "admin/station_codes.html",
        user=user,
        active_nav="station-codes",
        stations=stations,
        active_codes=active_codes,
        teacher_station_ids=sorted(settings.teacher_station_id_set),
        ttl_minutes=settings.station_code_ttl_minutes,
        total_stations=5,
    )


@router.get("/admin/schedule", response_class=HTMLResponse)
async def admin_schedule_page(
    request: Request,
    user: AuthUser | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    auth = _admin_only_page(request, user)
    if isinstance(auth, RedirectResponse):
        return auth

    images = await admin_ops_station_codes_schedule_list(db)
    return _render(
        request,
        "admin/schedule.html",
        user=auth,
        active_nav="schedule",
        images=images,
        max_size_mb=settings.max_schedule_size_mb,
        format_local=format_local,
    )


async def admin_ops_station_codes_schedule_list(
    db: AsyncSession,
) -> list[dict[str, Any]]:
    from app.services.schedule import list_schedule_images

    images = await list_schedule_images(db)
    return [
        {
            "id": image.id,
            "original_name": image.original_name,
            "is_active": image.is_active,
            "uploaded_by": image.uploaded_by,
            "uploaded_at": image.uploaded_at,
            "uploaded_at_local": format_local(image.uploaded_at),
            "image_url": (
                f"/api/admin/schedule/{image.id}/file"
                f"?v={int(ensure_utc(image.uploaded_at).timestamp())}"
            ),
        }
        for image in images
    ]
