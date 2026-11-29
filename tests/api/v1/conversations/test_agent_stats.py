"""GET /agent/stats and the "Klarifikasi" activity (roadmap 6.2): numbers from a real Telegram
chat, the window of today against yesterday, and workspace isolation."""

from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.agent import stats
from app.modules.auth.models import User
from app.modules.conversations.models import Message
from app.modules.workspaces.models import Workspace
from tests.api.webhooks.test_telegram_report_flow import Worker, _answer_everything, _joined
from tests.conftest import add_member, sign_in
from tests.telegram_fixtures import FakeTelegram


@pytest.fixture
def chat(client: AsyncClient, bot: FakeTelegram) -> Worker:
    return Worker(client, bot)


async def _get(client: AsyncClient, url: str, **params: Any) -> Any:
    response = await client.get(url, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True and body["errors"] == []
    return body["data"]


async def _report_then_stuck(chat: Worker) -> None:
    await _answer_everything(chat)
    await chat.tap("submit")
    await chat.say("mulai")
    await chat.share_location()
    await chat.say("Pak Asep")
    for text in ("banyak", "banyak", "luas sekali"):  # three unreadable areas
        await chat.say(text)
    await chat.tap("help")


async def test_numbers_come_from_the_chat(
    chat: Worker, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await _joined(chat, db, organization)
    await _report_then_stuck(chat)
    await sign_in(chat.client, user.email, organization.id)

    data = await _get(chat.client, "/api/v1/agent/stats")
    k = data["kpis"]
    assert k["conversations"] == {"value": 1, "previous": 0, "delta_pct": None}
    assert k["active_workers"] == 1 and k["reports"] == 1
    assert k["automation"] == {"percent": 100, "previous_percent": None}
    assert k["needs_help"] == {"value": 1, "urgent": 0}  # asked for help: not urgent
    assert k["response"]["median_seconds"] is not None
    assert k["response"]["median_seconds"] < 300

    hourly = data["hourly"]
    assert [h["hour"] for h in hourly] == list(range(len(hourly)))
    assert sum(h["conversations"] for h in hourly) == 1
    assert sum(h["taken_over"] for h in hourly) == 0

    tasks = {t["key"]: t for t in data["tasks"]["items"]}
    assert list(tasks) == ["collect", "remind", "clarify", "escalate", "other"]
    assert tasks["collect"]["count"] > 0 and tasks["clarify"]["count"] >= 3
    assert tasks["escalate"]["count"] == 2  # "gagal 3 kali" and "diteruskan ke admin"
    assert tasks["remind"]["count"] == 0
    assert sum(t["percent"] for t in tasks.values()) == 100

    channels = {c["type"]: c["status"] for c in data["channels"]["items"]}
    assert channels["telegram"] in ("connected", "problem")
    assert channels["whatsapp"] == "not_connected"

    clarified = await _get(chat.client, "/api/v1/activity", type="clarification_asked")
    assert [e["details"]["attempt"] for e in clarified] == [3, 2, 1]  # newest first
    assert clarified[0]["details"]["field"] == "land_area"
    assert clarified[0]["details"]["field_label"]
    assert clarified[0]["status"] == "done"


async def test_yesterday_is_the_comparison(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await _answer_everything(chat)
    await chat.tap("submit")
    # Every message of this chat moves to yesterday: today is empty, yesterday has one.
    await db.execute(
        update(Message)
        .where(Message.workspace_id == organization.id)
        .values(created_at=Message.created_at - timedelta(days=1))
    )
    await db.flush()

    out = await stats.stats(db, organization.id, now=now_utc())
    assert out.kpis.conversations.value == 0 and out.kpis.conversations.previous == 1
    assert out.kpis.automation.percent is None and out.kpis.automation.previous_percent == 100
    assert out.kpis.response.median_seconds is None
    assert out.kpis.response.previous_median_seconds is not None
    assert out.tasks.total == 0 and all(t.percent == 0 for t in out.tasks.items)


async def test_admin_messages_are_not_bot_tasks(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await chat.say("mulai")
    before = await stats.stats(db, organization.id)
    out = await db.scalar(select(Message).where(Message.direction == "out").limit(1))
    assert out is not None
    out.payload = {**out.payload, "admin_user_id": "x", "admin_name": "Rina"}
    await db.flush()
    after = await stats.stats(db, organization.id)
    assert after.tasks.total == before.tasks.total - 1
    assert sum(h.taken_over for h in after.hourly) == 1


async def test_other_workspace_and_no_session(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await _report_then_stuck(chat)
    assert (await chat.client.get("/api/v1/agent/stats")).status_code == 401

    other = Workspace(name="Dinas Pertanian Garut", type="organization")
    db.add(other)
    await db.flush()
    stranger = await add_member(db, other.id, email="ujang@example.com", role="reviewer")
    await sign_in(chat.client, stranger.email, other.id)
    data = await _get(chat.client, "/api/v1/agent/stats")
    assert data["kpis"]["conversations"]["value"] == 0
    assert data["kpis"]["needs_help"] == {"value": 0, "urgent": 0}
    assert data["tasks"]["total"] == 0
    assert data["channels"]["pending"] == 0
