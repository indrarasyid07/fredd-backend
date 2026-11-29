"""Recording and delivering webhook events (fitur umum Fase 6; B-XXX).

- `record` writes one outbox row per active webhook that wants the event, in the caller's
  transaction, so an event exists exactly when the change it reports does.
- `deliver_due` (cron, every minute) POSTs due rows as JSON with
  `X-Fluctuz-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>`; a 2xx marks it
  sent; otherwise it is tried again after 1, 5, 30, 120 and 720 minutes, then marked failed.
- Only https URLs whose host resolves to public addresses are accepted and called (no requests
  into private networks, checked again at send time).
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import socket
import uuid
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.webhooks.models import Webhook, WebhookDelivery

BACKOFF = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=12),
)
BATCH = 50
TIMEOUT_SECONDS = 10.0


class UnsafeUrl(ValueError):
    """Not https, or the host is (or resolves to) a private, loopback or reserved address."""


async def check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise UnsafeUrl("https")
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, parts.hostname, parts.port or 443)
    except OSError:
        raise UnsafeUrl("dns") from None
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise UnsafeUrl("private")


async def record(
    db: AsyncSession, workspace_id: uuid.UUID, event: str, payload: dict[str, Any]
) -> int:
    """Queue `event` for every active webhook of the workspace that wants it. Returns how many."""
    hooks = await db.scalars(
        select(Webhook).where(Webhook.workspace_id == workspace_id, Webhook.active.is_(True))
    )
    now = now_utc()
    count = 0
    for hook in hooks:
        if event not in (hook.events or []):
            continue
        db.add(
            WebhookDelivery(
                workspace_id=workspace_id,
                webhook_id=hook.id,
                event=event,
                payload={"event": event, "occurred_at": now.isoformat(), **payload},
                next_attempt_at=now,
                created_at=now,
            )
        )
        count += 1
    if count:
        await db.flush()
    return count


def signature(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + digest.hexdigest()


async def _post(url: str, body: bytes, headers: dict[str, str]) -> int:
    """The HTTP call (replaced in tests). Returns the status code."""
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
        response = await client.post(url, content=body, headers=headers)
        return response.status_code


async def send(db: AsyncSession, delivery: WebhookDelivery, hook: Webhook, now: datetime) -> None:
    body = json.dumps(delivery.payload, separators=(",", ":"), default=str).encode()
    stamp = str(int(now.timestamp()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Fluctuz-Webhook/1",
        "X-Fluctuz-Event": delivery.event,
        "X-Fluctuz-Delivery": str(delivery.id),
        "X-Fluctuz-Timestamp": stamp,
        "X-Fluctuz-Signature": signature(hook.secret, stamp, body),
    }
    delivery.attempts += 1
    status: int | None = None
    error: str | None = None
    try:
        await check_url(hook.url)
        status = await _post(hook.url, body, headers)
        if not 200 <= status < 300:
            error = f"HTTP {status}"
    except UnsafeUrl as exc:
        error = f"alamat ditolak ({exc})"
    except httpx.HTTPError as exc:
        error = type(exc).__name__
    delivery.last_status = status
    delivery.last_error = error
    hook.last_status, hook.last_error, hook.last_attempt_at = status, error, now
    if error is None:
        delivery.status = "sent"
        delivery.delivered_at = now
    elif delivery.attempts > len(BACKOFF):
        delivery.status = "failed"
    else:
        delivery.next_attempt_at = now + BACKOFF[delivery.attempts - 1]


async def deliver_due(db: AsyncSession, now: datetime | None = None) -> int:
    """Cron: send what is due (every workspace). Returns how many were tried."""
    at = now or now_utc()
    rows = (
        await db.execute(
            select(WebhookDelivery, Webhook)
            .join(Webhook, Webhook.id == WebhookDelivery.webhook_id)
            .where(WebhookDelivery.status == "pending", WebhookDelivery.next_attempt_at <= at)
            .order_by(WebhookDelivery.next_attempt_at)
            .limit(BATCH)
            .with_for_update(of=WebhookDelivery, skip_locked=True)
        )
    ).all()
    for delivery, hook in rows:
        if not hook.active:
            delivery.status = "failed"
            delivery.last_error = "webhook nonaktif"
            continue
        await send(db, delivery, hook, at)
    await db.commit()
    return len(rows)
