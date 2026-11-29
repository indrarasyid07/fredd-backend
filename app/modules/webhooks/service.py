"""Managing a workspace's webhooks (admin). Events: `report.verified`, `finding.opened`."""

import secrets
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit import service as audit
from app.modules.webhooks import delivery
from app.modules.webhooks.errors import TooManyWebhooks, UnsafeWebhookUrl, WebhookNotFound
from app.modules.webhooks.models import Webhook, WebhookDelivery
from app.modules.webhooks.schemas import (
    CreateWebhookRequest,
    DeliveryOut,
    UpdateWebhookRequest,
    WebhookCreatedOut,
    WebhookOut,
)
from app.modules.workspaces.service import ActiveMember

MAX_WEBHOOKS = 5


def _out(h: Webhook) -> WebhookOut:
    return WebhookOut(
        id=h.id,
        url=h.url,
        events=list(h.events or []),  # type: ignore[arg-type]
        active=h.active,
        last_status=h.last_status,
        last_error=h.last_error,
        last_attempt_at=h.last_attempt_at,
        created_at=h.created_at,
    )


async def _checked(url: str) -> str:
    try:
        await delivery.check_url(url)
    except delivery.UnsafeUrl:
        raise UnsafeWebhookUrl(field="url") from None
    return url


async def _get(db: AsyncSession, member: ActiveMember, webhook_id: uuid.UUID) -> Webhook:
    hook = await db.scalar(
        select(Webhook).where(Webhook.workspace_id == member.workspace_id, Webhook.id == webhook_id)
    )
    if hook is None:
        raise WebhookNotFound()
    return hook


async def list_webhooks(db: AsyncSession, member: ActiveMember) -> list[WebhookOut]:
    rows = await db.scalars(
        select(Webhook)
        .where(Webhook.workspace_id == member.workspace_id)
        .order_by(Webhook.created_at)
    )
    return [_out(h) for h in rows]


async def create_webhook(
    db: AsyncSession, member: ActiveMember, data: CreateWebhookRequest
) -> WebhookCreatedOut:
    count = await db.scalar(select(func.count()).where(Webhook.workspace_id == member.workspace_id))
    if (count or 0) >= MAX_WEBHOOKS:
        raise TooManyWebhooks()
    hook = Webhook(
        workspace_id=member.workspace_id,
        url=await _checked(data.url),
        secret=secrets.token_hex(32),
        events=sorted(set(data.events)),
        created_by_user_id=member.member.user_id,
    )
    db.add(hook)
    await db.flush()
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="webhook.created",
        target=str(hook.id),
        details={"url": hook.url, "events": hook.events},
    )
    await db.commit()
    await db.refresh(hook)
    return WebhookCreatedOut(**_out(hook).model_dump(), secret=hook.secret)


async def update_webhook(
    db: AsyncSession, member: ActiveMember, webhook_id: uuid.UUID, data: UpdateWebhookRequest
) -> WebhookOut:
    hook = await _get(db, member, webhook_id)
    changed: dict[str, object] = {}
    if data.url is not None and data.url != hook.url:
        hook.url = await _checked(data.url)
        changed["url"] = hook.url
    if data.events is not None:
        hook.events = sorted(set(data.events))
        changed["events"] = hook.events
    if data.active is not None and data.active != hook.active:
        hook.active = data.active
        changed["active"] = data.active
    if changed:
        await audit.record(
            db,
            workspace_id=member.workspace_id,
            actor_user_id=member.member.user_id,
            action="webhook.updated",
            target=str(hook.id),
            details=changed,
        )
        await db.commit()
        await db.refresh(hook)
    return _out(hook)


async def delete_webhook(db: AsyncSession, member: ActiveMember, webhook_id: uuid.UUID) -> None:
    hook = await _get(db, member, webhook_id)
    await db.delete(hook)
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="webhook.deleted",
        target=str(webhook_id),
        details={"url": hook.url},
    )
    await db.commit()


async def send_test(db: AsyncSession, member: ActiveMember, webhook_id: uuid.UUID) -> DeliveryOut:
    """A `ping` delivery sent right away (not retried), to check the receiving side."""
    hook = await _get(db, member, webhook_id)
    from app.core.time import now_utc

    now = now_utc()
    row = WebhookDelivery(
        workspace_id=member.workspace_id,
        webhook_id=hook.id,
        event="ping",
        payload={"event": "ping", "occurred_at": now.isoformat(), "webhook_id": str(hook.id)},
        next_attempt_at=now,
        created_at=now,
    )
    db.add(row)
    await db.flush()
    await delivery.send(db, row, hook, now)
    if row.status == "pending":
        row.status = "failed"  # a test is not retried
    await db.commit()
    return _delivery_out(row)


def _delivery_out(d: WebhookDelivery) -> DeliveryOut:
    return DeliveryOut(
        id=d.id,
        event=d.event,
        status=d.status,  # type: ignore[arg-type]
        attempts=d.attempts,
        last_status=d.last_status,
        last_error=d.last_error,
        created_at=d.created_at,
        delivered_at=d.delivered_at,
    )


async def list_deliveries(
    db: AsyncSession, member: ActiveMember, webhook_id: uuid.UUID
) -> list[DeliveryOut]:
    await _get(db, member, webhook_id)
    rows = await db.scalars(
        select(WebhookDelivery)
        .where(
            WebhookDelivery.workspace_id == member.workspace_id,
            WebhookDelivery.webhook_id == webhook_id,
        )
        .order_by(WebhookDelivery.created_at.desc())
        .limit(20)
    )
    return [_delivery_out(d) for d in rows]
