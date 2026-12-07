"""Laporan & Analitik (roadmap 11.3), for reviewers up. Every endpoint takes the same filters:
period, structure, region (a regency or district) and channel."""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import DB, ReviewerMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.analytics import pilot, service
from app.modules.analytics.repository import Filters
from app.modules.analytics.schemas import (
    AnalyticsChannel,
    AnalyticsPeriod,
    AnalyticsSummaryOut,
    AnalyticsTrendsOut,
    AnalyticsWorkersOut,
    PilotResultsOut,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR, 422: _ERR}


def _filters(
    member: ReviewerMember,
    form_id: uuid.UUID | None,
    region_id: uuid.UUID | None,
    channel: AnalyticsChannel | None,
) -> Filters:
    return Filters(
        workspace_id=member.workspace_id, form_id=form_id, region_id=region_id, channel=channel
    )


@router.get("/summary", response_model=ApiResponse[AnalyticsSummaryOut], responses=_GUARDS)
async def analytics_summary(
    member: ReviewerMember,
    db: DB,
    period: AnalyticsPeriod = "30d",
    form_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    channel: AnalyticsChannel | None = None,
):
    """KPIs against the previous period, condition mix, channel split and region options."""
    f = _filters(member, form_id, region_id, channel)
    return ok(await service.summary(db, f, period))


@router.get("/trends", response_model=ApiResponse[AnalyticsTrendsOut], responses=_GUARDS)
async def analytics_trends(
    member: ReviewerMember,
    db: DB,
    period: AnalyticsPeriod = "30d",
    form_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    channel: AnalyticsChannel | None = None,
):
    """Reports and incidents per day of the period, and reports per area per week (8 weeks)."""
    f = _filters(member, form_id, region_id, channel)
    return ok(await service.trends(db, f, period))


@router.get(
    "/extension-workers", response_model=ApiResponse[AnalyticsWorkersOut], responses=_GUARDS
)
async def analytics_extension_workers(
    member: ReviewerMember,
    db: DB,
    period: AnalyticsPeriod = "30d",
    form_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    channel: AnalyticsChannel | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
):
    """Active workers with the best reporting compliance in the period (a ranking, not a list)."""
    f = _filters(member, form_id, region_id, channel)
    return ok(await service.extension_workers(db, f, period, limit=limit))


@router.get("/pilot", response_model=ApiResponse[PilotResultsOut], responses={**_GUARDS, 404: _ERR})
async def analytics_pilot(
    member: ReviewerMember,
    db: DB,
    form_id: uuid.UUID,
    start: date | None = None,
):
    """Pilot results for one structure: completion, time to first report, weekly retention and
    where unfinished drafts stopped. `start` defaults to the day the first worker joined."""
    return ok(await pilot.results(db, member.workspace_id, form_id, start))
