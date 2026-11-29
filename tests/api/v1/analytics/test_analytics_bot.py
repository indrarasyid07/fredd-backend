"""Automation and reply time on /analytics/summary come from real conversations: a report made
through the Telegram flow, then an admin takeover of that conversation."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.activity import service as activity
from app.modules.analytics import service
from app.modules.analytics.repository import Filters
from app.modules.workspaces.models import Workspace
from tests.api.webhooks.test_telegram_report_flow import (
    Worker,
    _answer_everything,
    _conversation,
    _joined,
)
from tests.telegram_fixtures import FakeTelegram


@pytest.fixture
def chat(client: AsyncClient, bot: FakeTelegram) -> Worker:
    return Worker(client, bot)


async def test_automation_and_reply_time(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await _answer_everything(chat)
    await chat.tap("submit")
    f = Filters(workspace_id=organization.id)

    kpis = (await service.summary(db, f, "7d")).kpis
    assert kpis.reports.value == 1 and kpis.automation.conversations == 1
    assert kpis.automation.percent == 100
    assert kpis.response.median_seconds is not None and kpis.response.median_seconds < 300
    whatsapp = (await service.summary(db, Filters(organization.id, channel="whatsapp"), "7d")).kpis
    assert whatsapp.response.median_seconds is None

    conversation = await _conversation(db)
    await activity.record(
        db,
        workspace_id=organization.id,
        type="taken_over",
        status="done",
        channel="telegram",
        extension_worker_id=conversation.extension_worker_id,
        conversation_id=conversation.id,
        details={},
    )
    await db.flush()
    assert (await service.summary(db, f, "7d")).kpis.automation.percent == 0
