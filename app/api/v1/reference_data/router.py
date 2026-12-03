"""Reference data visible to the active workspace: platform rows (Kemendagri regions, standard
commodities and units) plus the workspace's own. Any member may read; a Structure Editor manages
the workspace's own commodities, farmer groups and units (roadmap 2.9)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import DB, EditorMember, ReviewerMember
from app.api.pagination import Cursor, Limit, decode_cursor, encode_cursor
from app.api.responses import ApiErrorResponse, ApiResponse, Pagination, ok
from app.modules.reference_data import service
from app.modules.reference_data.constants import ReferenceType, RegionLevel
from app.modules.reference_data.schemas import (
    ReferenceImportIn,
    ReferenceImportOut,
    ReferenceItemIn,
    ReferenceItemOut,
    ReferenceItemUpdate,
    ReferenceSummaryOut,
    RegionPathOut,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {400: _ERR, 401: _ERR, 403: _ERR, 404: _ERR, 422: _ERR}


@router.get("", response_model=ApiResponse[list[ReferenceItemOut]], responses=_GUARDS)
async def list_reference_data(
    member: ReviewerMember,
    db: DB,
    type: Annotated[ReferenceType, Query(description="Jenis data rujukan.")],
    parent_id: Annotated[uuid.UUID | None, Query(description="Anak dari baris ini.")] = None,
    level: Annotated[RegionLevel | None, Query(description="Tingkat wilayah.")] = None,
    q: Annotated[
        str | None, Query(min_length=2, max_length=100, description="Cari nama/alias.")
    ] = None,
    geometry: Annotated[
        bool, Query(description="Sertakan batas wilayah (GeoJSON), maks. 50 baris.")
    ] = False,
    limit: Limit = 20,
    cursor: Cursor = None,
):
    items, more = await service.list_items(
        db,
        member.workspace.id,
        type_=type,
        parent_id=parent_id,
        level=level,
        q=q,
        after=decode_cursor(cursor, 2),
        limit=limit,
        with_geometry=geometry,
    )
    next_cursor = encode_cursor(list(more)) if more else None
    return ok(
        items,
        pagination=Pagination(next_cursor=next_cursor, limit=limit, has_more=more is not None),
    )


@router.get("/locate", response_model=ApiResponse[RegionPathOut], responses=_GUARDS)
async def locate_point(
    _: ReviewerMember,
    db: DB,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lng: Annotated[float, Query(ge=-180, le=180)],
):
    return ok(await service.locate(db, lat=lat, lng=lng))


@router.get("/summary", response_model=ApiResponse[ReferenceSummaryOut], responses=_GUARDS)
async def reference_summary(member: ReviewerMember, db: DB):
    """How many rows of each type the workspace sees, platform and its own."""
    return ok(await service.summary(db, member.workspace.id))


@router.post("", response_model=ApiResponse[ReferenceItemOut], responses={**_GUARDS, 409: _ERR})
async def create_reference_item(body: ReferenceItemIn, member: EditorMember, db: DB):
    item = await service.create_item(db, member.workspace.id, member.member.user_id, body)
    return ok(item, message="Entri data rujukan ditambahkan.")


@router.post(
    "/import", response_model=ApiResponse[ReferenceImportOut], responses={**_GUARDS, 409: _ERR}
)
async def import_reference_data(body: ReferenceImportIn, member: EditorMember, db: DB):
    """CSV as text; every row error comes back as `errors[].field` = `rows.<n>.<kolom>`."""
    result = await service.import_csv(db, member.workspace.id, member.member.user_id, body)
    return ok(
        result,
        message=f"{result.created} entri ditambahkan, {result.updated} diperbarui.",
    )


@router.patch(
    "/{item_id}", response_model=ApiResponse[ReferenceItemOut], responses={**_GUARDS, 409: _ERR}
)
async def update_reference_item(
    item_id: uuid.UUID, body: ReferenceItemUpdate, member: EditorMember, db: DB
):
    item = await service.update_item(db, member.workspace.id, member.member.user_id, item_id, body)
    return ok(item, message="Entri data rujukan disimpan.")


@router.delete("/{item_id}", response_model=ApiResponse[None], responses=_GUARDS)
async def delete_reference_item(item_id: uuid.UUID, member: EditorMember, db: DB):
    await service.delete_item(db, member.workspace.id, member.member.user_id, item_id)
    return ok(None, message="Entri data rujukan dihapus.")
