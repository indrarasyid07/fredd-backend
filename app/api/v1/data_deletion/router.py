"""Penghapusan data organisasi (B-XXX): admins only."""

from typing import Any

from fastapi import APIRouter

from app.api.deps import DB, AdminMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.data_deletion import service
from app.modules.data_deletion.schemas import (
    DataDeletionOut,
    DataDeletionStateOut,
    RequestDeletionRequest,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR}


@router.get("", response_model=ApiResponse[DataDeletionStateOut], responses=_GUARDS)
async def get_deletion(member: AdminMember, db: DB):
    """The scheduled (or latest) request and what a deletion would remove now."""
    return ok(await service.get_state(db, member))


@router.post(
    "",
    response_model=ApiResponse[DataDeletionOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def request_deletion(body: RequestDeletionRequest, member: AdminMember, db: DB):
    """Schedule the deletion of the organization's field data, 7 days from now."""
    out = await service.request_deletion(db, member, body.confirm_name)
    return ok(out, message="Penghapusan data dijadwalkan.")


@router.post(
    "/cancel", response_model=ApiResponse[DataDeletionOut], responses={**_GUARDS, 404: _ERR}
)
async def cancel_deletion(member: AdminMember, db: DB):
    """Cancel the scheduled deletion."""
    out = await service.cancel_deletion(db, member)
    return ok(out, message="Penghapusan data dibatalkan.")
