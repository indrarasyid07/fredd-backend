"""Jawab sekaligus over the Telegram webhook (multi-answer-chat.md): the organization's switch, one
confirmation for several answers, and the line in Aktivitas Agent."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.activity.models import ActivityEvent
from app.modules.workspaces.models import Workspace
from tests.api.webhooks.test_telegram_report_flow import Worker, _conversation, _joined
from tests.telegram_fixtures import FakeTelegram


@pytest.fixture
def chat(client: AsyncClient, bot: FakeTelegram) -> Worker:
    return Worker(client, bot)


async def _switch_on(db: AsyncSession, organization: Workspace) -> None:
    organization.settings = {**organization.settings, "agent": {"multi_answers": True}}
    await db.flush()


async def test_several_answers_confirmed_with_one_tap(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _switch_on(db, organization)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    (confirm,) = await chat.say("Pak Slamet, 2 ha, sehat")
    assert confirm.startswith("Saya catat:") and "*2 ha*" in confirm

    (next_question,) = await chat.tap(chat.button("Ya, betul"))
    assert next_question.startswith("5/5 ")
    conversation = await _conversation(db)
    answers = conversation.state["answers"]
    assert (answers["farmer_name"], answers["land_area"], answers["condition"]) == (
        "Pak Slamet",
        "2",
        "healthy",
    )
    event = await db.scalar(
        select(ActivityEvent).where(ActivityEvent.type == "answers_read_together")
    )
    assert event is not None and event.status == "done"
    assert event.details["fields"] == "farmer_name,land_area,condition"
    assert event.details["count"] == 3 and event.details["fixed"] is None


async def test_switched_off_reads_one_answer(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    (reply,) = await chat.say("Pak Slamet, 2 ha, sehat")
    assert "3/5" in reply
    conversation = await _conversation(db)
    assert conversation.state["answers"]["farmer_name"] == "Pak Slamet, 2 ha, sehat"
