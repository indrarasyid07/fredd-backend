"""Webhooks of the active workspace (admin, fitur umum Fase 6)."""

import uuid
from typing import Any

from fastapi import APIRouter

from app.api.deps import DB, AdminMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.webhooks import service
from app.modules.webhooks.schemas import (
    CreateWebhookRequest,
    DeliveryOut,
    UpdateWebhookRequest,
    WebhookCreatedOut,
    WebhookOut,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR, 422: _ERR}
_ONE: dict[int | str, dict[str, Any]] = {**_GUARDS, 404: _ERR}


@router.get("", response_model=ApiResponse[list[WebhookOut]], responses=_GUARDS)
async def list_webhooks(member: AdminMember, db: DB):
    return ok(await service.list_webhooks(db, member))


@router.post("", response_model=ApiResponse[WebhookCreatedOut], responses={**_GUARDS, 409: _ERR})
async def create_webhook(data: CreateWebhookRequest, member: AdminMember, db: DB):
    """https only, public hosts only; at most 5. The signing secret is returned only here."""
    return ok(await service.create_webhook(db, member, data), message="Webhook ditambahkan.")


@router.patch("/{webhook_id}", response_model=ApiResponse[WebhookOut], responses=_ONE)
async def update_webhook(
    webhook_id: uuid.UUID, data: UpdateWebhookRequest, member: AdminMember, db: DB
):
    return ok(
        await service.update_webhook(db, member, webhook_id, data), message="Webhook disimpan."
    )


@router.delete("/{webhook_id}", response_model=ApiResponse[None], responses=_ONE)
async def delete_webhook(webhook_id: uuid.UUID, member: AdminMember, db: DB):
    await service.delete_webhook(db, member, webhook_id)
    return ok(None, message="Webhook dihapus.")


@router.post("/{webhook_id}/test", response_model=ApiResponse[DeliveryOut], responses=_ONE)
async def test_webhook(webhook_id: uuid.UUID, member: AdminMember, db: DB):
    """Send a `ping` now and return how it went."""
    return ok(await service.send_test(db, member, webhook_id))


@router.get(
    "/{webhook_id}/deliveries", response_model=ApiResponse[list[DeliveryOut]], responses=_ONE
)
async def list_deliveries(webhook_id: uuid.UUID, member: AdminMember, db: DB):
    """The 20 most recent deliveries."""
    return ok(await service.list_deliveries(db, member, webhook_id))
