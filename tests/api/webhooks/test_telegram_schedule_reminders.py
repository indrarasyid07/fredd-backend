"""Reminders on a reporting schedule (B-XXX): one reminder when a scheduled report is overdue,
none again until a new report, none inside quiet hours, during a draft or for another topic."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.activity.models import ActivityEvent
from app.modules.conversations import jobs
from app.modules.extension_workers.models import FormAssignment
from app.modules.forms.models import Form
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


async def _scheduled(
    chat: Worker, db: AsyncSession, organization: Workspace, *, joined_ago: timedelta
) -> None:
    await _joined(chat, db, organization)
    form = await db.scalar(select(Form).order_by(Form.created_at.desc()))
    assert form is not None
    form.settings = {**form.settings, "check_every_hours": 24}
    assignment = await db.scalar(select(FormAssignment))
    assert assignment is not None
    assignment.created_at = now_utc() - joined_ago
    await db.flush()


async def _run(bot: FakeTelegram) -> list[str]:
    before = len(bot.sent)
    await jobs.send_schedule_reminders_job()
    return [out.text for _, out in bot.sent[before:]]


async def _reminders(db: AsyncSession) -> int:
    count = (
        select(func.count())
        .select_from(ActivityEvent)
        .where(
            ActivityEvent.type == "reminder_sent",
            ActivityEvent.details["kind"].astext == "schedule",
        )
    )
    return await db.scalar(count) or 0


async def test_an_overdue_worker_is_reminded_once(
    chat: Worker, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _scheduled(chat, db, organization, joined_ago=timedelta(hours=30))
    (text,) = await _run(bot)
    assert "Survei Tanaman" in text and "sudah waktunya" in text
    assert [b.value for b in bot.sent[-1][1].buttons] == ["lapor"]
    assert await _run(bot) == []  # once per overdue period
    assert await _reminders(db) == 1
    (first,) = await chat.tap("lapor")  # the button starts the report
    assert "1/5" in first


async def test_not_yet_due_or_reported_since(
    chat: Worker, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _scheduled(chat, db, organization, joined_ago=timedelta(hours=2))
    assert await _run(bot) == []
    await _answer_everything(chat)
    await chat.tap(chat.button("Kirim"))
    assignment = await db.scalar(select(FormAssignment))
    assert assignment is not None
    assignment.created_at = now_utc() - timedelta(hours=40)
    await db.flush()
    assert await _run(bot) == []  # the report a moment ago restarted the clock


async def test_quiet_hours_and_open_drafts_wait(
    chat: Worker, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _scheduled(chat, db, organization, joined_ago=timedelta(hours=30))
    organization.quiet_hours = {"start": "00:00", "end": "23:59"}
    await db.flush()
    assert await _run(bot) == []

    organization.quiet_hours = None
    await chat.say("mulai")  # a draft is open: draft reminders take care of it
    assert (await _conversation(db)).status == "asking"
    assert await _run(bot) == []
    assert await _reminders(db) == 0
