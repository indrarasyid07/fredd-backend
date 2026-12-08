"""Ringkasan harian (B-XXX): the signed-in member's own opt-in."""

from typing import Any

from fastapi import APIRouter

from app.api.deps import DB, ReviewerMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.digests import service
from app.modules.digests.schemas import DigestOut, UpdateDigestRequest

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR}


@router.get("", response_model=ApiResponse[DigestOut], responses=_GUARDS)
async def get_digest(member: ReviewerMember, db: DB):
    """Whether I get the daily summary email of this workspace."""
    return ok(await service.get(db, member))


@router.put("", response_model=ApiResponse[DigestOut], responses={**_GUARDS, 422: _ERR})
async def update_digest(body: UpdateDigestRequest, member: ReviewerMember, db: DB):
    """Turn my daily summary email on or off."""
    return ok(await service.set_subscribed(db, member, body.subscribed))
