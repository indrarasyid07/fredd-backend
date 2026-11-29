"""Findings of the active workspace (fitur umum Fase 3): follow-up with owner, due date and
actions. Reviewers and up read and work on them."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query

from app.api.deps import DB, ReviewerMember
from app.api.pagination import Cursor, Limit, decode_cursor, encode_cursor
from app.api.responses import ApiErrorResponse, ApiResponse, Pagination, ok
from app.modules.findings import service
from app.modules.findings.schemas import (
    CreateFindingRequest,
    FindingOut,
    FindingSummaryOut,
    UpdateFindingRequest,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {400: _ERR, 401: _ERR, 403: _ERR, 422: _ERR}


@router.get("", response_model=ApiResponse[list[FindingOut]], responses=_GUARDS)
async def list_findings(
    member: ReviewerMember,
    db: DB,
    status: Annotated[
        Literal["open", "done", "all"],
        Query(description="open: terbuka; done: selesai/batal."),
    ] = "open",
    report_id: uuid.UUID | None = None,
    subject_id: uuid.UUID | None = None,
    mine: Annotated[bool, Query(description="Hanya yang saya tindak lanjuti.")] = False,
    overdue: Annotated[bool, Query(description="Hanya yang terbuka dan lewat tenggat.")] = False,
    limit: Limit = 20,
    cursor: Cursor = None,
):
    """Newest first."""
    items, more = await service.list_findings(
        db, member, status=status, report_id=report_id, subject_id=subject_id, mine=mine,
        overdue=overdue, after=decode_cursor(cursor, 2), limit=limit,
    )  # fmt: skip
    next_cursor = encode_cursor(list(more)) if more else None
    return ok(
        items,
        pagination=Pagination(next_cursor=next_cursor, limit=limit, has_more=more is not None),
    )


@router.get("/summary", response_model=ApiResponse[FindingSummaryOut], responses=_GUARDS)
async def findings_summary(member: ReviewerMember, db: DB):
    """Open, overdue, and open for me (the sidebar badge and the dashboard card)."""
    return ok(await service.summary(db, member))


@router.post("", response_model=ApiResponse[FindingOut], responses=_GUARDS)
async def create_finding(data: CreateFindingRequest, member: ReviewerMember, db: DB):
    """Open a finding by hand, from a report or a subject. Audited."""
    return ok(await service.create_finding(db, member, data), message="Temuan dibuat.")


@router.get(
    "/{finding_id}", response_model=ApiResponse[FindingOut], responses={**_GUARDS, 404: _ERR}
)
async def get_finding(finding_id: uuid.UUID, member: ReviewerMember, db: DB):
    return ok(await service.get_finding(db, member, finding_id))


@router.patch(
    "/{finding_id}", response_model=ApiResponse[FindingOut], responses={**_GUARDS, 404: _ERR}
)
async def update_finding(
    finding_id: uuid.UUID, data: UpdateFindingRequest, member: ReviewerMember, db: DB
):
    """Edit, assign, set actions, change status. Closing as resolved needs a resolution."""
    out = await service.update_finding(db, member, finding_id, data)
    return ok(out, message="Temuan disimpan.")
