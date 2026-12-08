"""Ringkasan harian (B-XXX): opt in and out, one email per day after the send hour, numbers of
the day before only, approved members only."""

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.digests import service
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import _topic
from tests.conftest import Outbox, sign_in

URL = "/api/v1/digest"
# 08:00 in Jakarta on 18 November 2026: past the send hour (07:00).
NOW = datetime(2026, 11, 18, 1, 0, tzinfo=UTC)


def jakarta(day: int, hour: int) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=UTC) - timedelta(hours=7)


async def test_opt_in_and_out(client: AsyncClient, organization: Workspace, user: User) -> None:
    await sign_in(client, user.email, organization.id)
    assert (await client.get(URL)).json()["data"] == {"subscribed": False, "hour": 7}
    assert (await client.put(URL, json={"subscribed": True})).json()["data"]["subscribed"]
    assert (await client.get(URL)).json()["data"]["subscribed"] is True
    await client.put(URL, json={"subscribed": False})
    assert (await client.get(URL)).json()["data"]["subscribed"] is False


async def test_one_summary_of_yesterday(
    client: AsyncClient,
    db: AsyncSession,
    organization: Workspace,
    user: User,
    outbox: Outbox,
) -> None:
    topic = await _topic(db, organization)
    await topic.report(db, received_at=jakarta(17, 9))
    await topic.report(db, received_at=jakarta(17, 15))
    await topic.report(db, received_at=jakarta(18, 7))  # today: tomorrow's summary
    await db.commit()
    await sign_in(client, user.email, organization.id)
    await client.put(URL, json={"subscribed": True})

    assert await service.send_due(db, now=jakarta(18, 6)) == 0  # before the send hour
    assert await service.send_due(db, now=NOW) == 1
    to, subject, body = outbox[-1]
    assert to == user.email and subject == "Ringkasan Dinas Pertanian Cianjur · 17-11-2026"
    assert "2 laporan masuk" in body
    assert await service.send_due(db, now=NOW + timedelta(hours=3)) == 0  # once a day
    assert await service.send_due(db, now=NOW + timedelta(days=1)) == 1
