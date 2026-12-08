"""The dashboard's numbers (roadmap 4.2) and generic widget data per structure (4.7), for
reviewers up."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response

from app.api.deps import DB, EditorMember, ReviewerMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.dashboard import layouts, service
from app.modules.dashboard import map as report_map
from app.modules.dashboard.schemas import (
    BoundariesOut,
    DashboardLayoutIn,
    DashboardLayoutOut,
    DashboardRange,
    DashboardSettingsIn,
    DashboardSettingsOut,
    DashboardSummaryOut,
    FieldMonitorOut,
    FormDashboardOut,
    ReportMapOut,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR, 422: _ERR}


@router.get("/summary", response_model=ApiResponse[DashboardSummaryOut], responses=_GUARDS)
async def dashboard_summary(member: ReviewerMember, db: DB, range: DashboardRange = "today"):  # noqa: A002
    return ok(await service.summary(db, member.workspace_id, range))


@router.get(
    "/forms/{form_id}",
    response_model=ApiResponse[FormDashboardOut],
    responses={**_GUARDS, 404: _ERR},
)
async def form_dashboard(
    form_id: uuid.UUID,
    member: ReviewerMember,
    db: DB,
    range: DashboardRange = "today",  # noqa: A002
):
    """Generic widget data for one structure: totals, 7-day trend, every choice and number
    field, top regencies (roadmap 4.7)."""
    return ok(await service.form_dashboard(db, member.workspace_id, form_id, range))


@router.get("/settings", response_model=ApiResponse[DashboardSettingsOut], responses=_GUARDS)
async def dashboard_settings(member: ReviewerMember, db: DB):
    """Which structure the dashboard opens on; null: every structure together (11.3b)."""
    return ok(await layouts.get_settings(db, member.workspace_id))


@router.put(
    "/settings",
    response_model=ApiResponse[DashboardSettingsOut],
    responses={**_GUARDS, 404: _ERR},
)
async def update_dashboard_settings(body: DashboardSettingsIn, member: EditorMember, db: DB):
    """Set the structure the dashboard opens on, for everyone in the workspace."""
    data = await layouts.set_default_form(db, member.workspace_id, body.default_form_id)
    return ok(data, message="Tampilan bawaan dashboard disimpan.")


@router.get(
    "/forms/{form_id}/layout",
    response_model=ApiResponse[DashboardLayoutOut],
    responses={**_GUARDS, 404: _ERR},
)
async def form_dashboard_layout(form_id: uuid.UUID, member: ReviewerMember, db: DB):
    """The widgets saved for a structure; `widgets` null: its sector's default layout."""
    return ok(await layouts.get_layout(db, member.workspace_id, form_id))


@router.put(
    "/forms/{form_id}/layout",
    response_model=ApiResponse[DashboardLayoutOut],
    responses={**_GUARDS, 404: _ERR},
)
async def save_form_dashboard_layout(
    form_id: uuid.UUID, body: DashboardLayoutIn, member: EditorMember, db: DB
):
    """Arrange a structure's dashboard from the widget catalogue (roadmap 11.3b, D17)."""
    data = await layouts.save_layout(
        db, member.workspace_id, form_id, body.widgets, member.member.user_id
    )
    return ok(data, message="Tata letak dashboard disimpan.")


@router.delete(
    "/forms/{form_id}/layout",
    response_model=ApiResponse[DashboardLayoutOut],
    responses={**_GUARDS, 404: _ERR},
)
async def reset_form_dashboard_layout(form_id: uuid.UUID, member: EditorMember, db: DB):
    """Back to the sector's default layout."""
    data = await layouts.reset_layout(db, member.workspace_id, form_id)
    return ok(data, message="Dashboard kembali ke tata letak bawaan.")


@router.get("/map", response_model=ApiResponse[ReportMapOut], responses={**_GUARDS, 404: _ERR})
async def dashboard_map(
    member: ReviewerMember,
    db: DB,
    range: DashboardRange = "today",  # noqa: A002
    form_id: uuid.UUID | None = None,
    color_by: Annotated[
        str | None,
        Query(max_length=64, description="Kunci isian pilihan tunggal yang mewarnai peta."),
    ] = None,
    value: Annotated[
        list[str] | None,
        Query(description="Hanya nilai ini (boleh berulang; `unknown` = tanpa jawaban)."),
    ] = None,
):
    """Regencies and the newest located reports for the map (roadmap 5.2). Without `form_id`
    the crop condition colours it; with one, its condition, `color_by`, its `status` field or
    its first single choice. Health structures send regions only (≥ 5 reports)."""
    data = await report_map.report_map(
        db,
        member.workspace_id,
        range_=range,
        form_id=form_id,
        color_by=color_by,
        values=[v[:200] for v in (value or [])][:20],
    )
    return ok(data)


@router.get("/boundaries", response_model=ApiResponse[BoundariesOut], responses=_GUARDS)
async def region_boundaries(
    member: ReviewerMember,
    db: DB,
    response: Response,
    id: Annotated[list[uuid.UUID], Query(description="Wilayah (maks. 100).")],  # noqa: A002
):
    """Simplified outlines of regions for the map's region layer; platform data, cached a day."""
    response.headers["Cache-Control"] = "private, max-age=86400"
    return ok(await report_map.region_boundaries(db, id))


@router.get("/field-workers", response_model=ApiResponse[FieldMonitorOut], responses=_GUARDS)
async def field_workers(member: ReviewerMember, db: DB, range: DashboardRange = "today"):  # noqa: A002
    """Pantauan Lapangan (roadmap 5.2): every active worker with the place and condition of their
    newest report in the range, list tabs, legend and the page's headline numbers. Health
    structures never give a point."""
    return ok(await report_map.field_monitor(db, member.workspace_id, range))
