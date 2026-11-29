"""Subjects of the active workspace (fitur umum Fase 2): what reports are about."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import DB, EditorMember, ReviewerMember
from app.api.pagination import Cursor, Limit, decode_cursor, encode_cursor
from app.api.responses import ApiErrorResponse, ApiResponse, Pagination, ok
from app.modules.subjects import service
from app.modules.subjects.schemas import (
    CreateSubjectRequest,
    Kind,
    SubjectKindOut,
    SubjectOut,
    SubjectStatus,
    UpdateSubjectRequest,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {400: _ERR, 401: _ERR, 403: _ERR, 422: _ERR}


@router.get("", response_model=ApiResponse[list[SubjectOut]], responses=_GUARDS)
async def list_subjects(
    member: ReviewerMember,
    db: DB,
    kind: Kind | None = None,
    q: Annotated[str | None, Query(max_length=60)] = None,
    status: SubjectStatus | None = None,
    limit: Limit = 20,
    cursor: Cursor = None,
):
    """Most recently changed first. `q` matches code or name."""
    items, more = await service.list_subjects(
        db, member, kind=kind, query=q, status=status, after=decode_cursor(cursor, 2), limit=limit
    )
    next_cursor = encode_cursor(list(more)) if more else None
    return ok(
        items,
        pagination=Pagination(next_cursor=next_cursor, limit=limit, has_more=more is not None),
    )


@router.get("/kinds", response_model=ApiResponse[list[SubjectKindOut]], responses=_GUARDS)
async def list_kinds(member: ReviewerMember, db: DB):
    """Kinds that have active subjects, with how many."""
    return ok(await service.kinds(db, member))


@router.post("", response_model=ApiResponse[SubjectOut], responses={**_GUARDS, 409: _ERR})
async def create_subject(data: CreateSubjectRequest, member: EditorMember, db: DB):
    """Add a subject before any report names it. Same kind and code (ignoring case) → 409."""
    return ok(await service.create_subject(db, member, data), message="Subjek ditambahkan.")


@router.get(
    "/{subject_id}", response_model=ApiResponse[SubjectOut], responses={**_GUARDS, 404: _ERR}
)
async def get_subject(subject_id: uuid.UUID, member: ReviewerMember, db: DB):
    return ok(await service.get_subject(db, member, subject_id))


@router.patch(
    "/{subject_id}",
    response_model=ApiResponse[SubjectOut],
    responses={**_GUARDS, 404: _ERR, 409: _ERR},
)
async def update_subject(
    subject_id: uuid.UUID, data: UpdateSubjectRequest, member: EditorMember, db: DB
):
    """Code, name, attributes (replaced whole) or status (archive). Audited."""
    return ok(
        await service.update_subject(db, member, subject_id, data), message="Subjek disimpan."
    )
