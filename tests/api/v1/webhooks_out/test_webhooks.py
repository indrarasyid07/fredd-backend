"""Outgoing webhooks (fitur umum Fase 6): admins register https URLs on public hosts; a verified
report and an opened finding are queued in the same transaction and delivered signed by a cron,
with retries; a test ping goes out at once."""

import hashlib
import hmac
import json
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.auth.models import User
from app.modules.webhooks import delivery
from app.modules.webhooks.models import WebhookDelivery
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_calc_fields import _report
from tests.conftest import add_member, sign_in

URL = "/api/v1/webhooks"
SENT: list[dict[str, Any]] = []


@pytest.fixture(autouse=True)
def fake_http(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """No real DNS or HTTP: public hosts resolve to 203.0.113.10, "lokal.test" to 10.0.0.5;
    the receiver answers with the status queued in `replies` (200 when empty)."""
    SENT.clear()
    replies: list[int] = []

    async def check(url: str) -> None:
        if not url.startswith("https://") or "lokal.test" in url:
            raise delivery.UnsafeUrl("private")

    async def post(url: str, body: bytes, headers: dict[str, str]) -> int:
        SENT.append({"url": url, "body": body, "headers": headers})
        return replies.pop(0) if replies else 200

    monkeypatch.setattr(delivery, "check_url", check)
    monkeypatch.setattr(delivery, "_post", post)
    fake_http.replies = replies  # type: ignore[attr-defined]
    return SENT


async def _hook(client: AsyncClient, events: list[str]) -> dict[str, Any]:
    response = await client.post(
        URL, json={"url": "https://lis.contoh.id/fluctuz", "events": events}
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_signed_delivery_of_subscribed_events_with_retry(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await sign_in(client, user.email, organization.id)
    hook = await _hook(client, ["finding.opened"])
    assert len(hook["secret"]) == 64
    assert "secret" not in (await client.get(URL)).json()["data"][0]

    fake_http.replies.append(503)  # type: ignore[attr-defined]
    await _report(db, organization, {"spesies": "kucing", "berat": "4", "suhu": "39.4"})
    now = now_utc()
    assert await delivery.deliver_due(db, now) == 1
    (row,) = (await db.scalars(select(WebhookDelivery))).all()
    await db.refresh(row)
    assert (row.status, row.attempts, row.last_error) == ("pending", 1, "HTTP 503")
    assert await delivery.deliver_due(db, now + timedelta(seconds=30)) == 0  # waits 1 minute
    assert await delivery.deliver_due(db, now + timedelta(minutes=2)) == 1
    await db.refresh(row)
    assert row.status == "sent" and row.attempts == 2

    last = SENT[-1]
    body = json.loads(last["body"])
    assert body["event"] == "finding.opened" and body["finding"]["source"] == "out_of_spec"
    stamp = last["headers"]["X-Fluctuz-Timestamp"]
    expected = hmac.new(
        hook["secret"].encode(), f"{stamp}.".encode() + last["body"], hashlib.sha256
    )
    assert last["headers"]["X-Fluctuz-Signature"] == "sha256=" + expected.hexdigest()


async def test_verified_report_event_and_unsubscribed_events(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await sign_in(client, user.email, organization.id)
    await _hook(client, ["report.verified"])
    report = await _report(
        db, organization, {"spesies": "anjing", "berat": "10", "suhu": "38", "asesmen": "Sehat"}
    )
    assert (await client.post(f"/api/v1/reports/{report.id}/verify")).status_code == 200
    await delivery.deliver_due(db)
    (only,) = SENT
    body = json.loads(only["body"])
    assert body["event"] == "report.verified" and body["report"]["code"] == report.code
    assert {f["key"]: f["display"] for f in body["report"]["fields"]}["dosis"] == "1 mg"


async def test_unsafe_urls_ping_and_admin_only(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await sign_in(client, user.email, organization.id)
    for url in ("http://lis.contoh.id/x", "https://lokal.test/x"):
        refused = await client.post(URL, json={"url": url, "events": ["report.verified"]})
        assert refused.status_code == 422
        assert refused.json()["errors"][0]["code"] == "unsafe_webhook_url"
    hook = await _hook(client, ["report.verified"])
    fake_http.replies.append(500)  # type: ignore[attr-defined]
    ping = (await client.post(f"{URL}/{hook['id']}/test")).json()["data"]
    assert (ping["event"], ping["status"], ping["last_status"]) == ("ping", "failed", 500)
    listed = (await client.get(f"{URL}/{hook['id']}/deliveries")).json()["data"]
    assert [d["event"] for d in listed] == ["ping"]

    reviewer = await add_member(db, organization.id, email="rina@example.com", role="reviewer")
    await sign_in(client, reviewer.email, organization.id)
    assert (await client.get(URL)).status_code == 403
