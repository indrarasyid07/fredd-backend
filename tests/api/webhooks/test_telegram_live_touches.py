"""Live-chat touches on the webhook (roadmap 12.7): a question answered by the language model,
the last report's answer one tap away, and "rekap"."""

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import answers
from app.modules.conversations.engine import copy
from app.modules.forms.schemas import FieldDefinition
from app.modules.workspaces.models import Workspace
from tests.api.webhooks.test_telegram_report_flow import Worker, _answer_everything, _joined
from tests.telegram_fixtures import FakeTelegram


class FakeExplainer:
    def __init__(self, reply: str | None) -> None:
        self.reply = reply
        self.asked: list[tuple[str, str, str]] = []

    async def explain(
        self, field: FieldDefinition, said: str, *, topic: str, agent_name: str
    ) -> str | None:
        self.asked.append((field.key, said, topic))
        return self.reply


@pytest.fixture
def chat(client: Any, bot: FakeTelegram) -> Worker:
    return Worker(client, bot)


async def test_question_mid_report_is_answered_by_the_model(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeExplainer("Biar petugas tahu lahan itu punya siapa.")
    monkeypatch.setattr(answers, "explain_override", model)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    replies = await chat.say("kenapa harus nama petani?")
    assert replies[0] == "Biar petugas tahu lahan itu punya siapa."
    assert "2/5" in replies[-1]
    assert model.asked == [("farmer_name", "kenapa harus nama petani?", model.asked[0][2])]
    assert "3/5" in (await chat.say("Pak Slamet"))[0]  # the question was not a failed answer


async def test_question_falls_back_when_the_model_has_no_answer(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(answers, "explain_override", FakeExplainer(None))
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    replies = await chat.say("kenapa harus nama petani?")
    assert replies[0] == copy.QUESTION_FALLBACK and "2/5" in replies[-1]


async def test_question_is_not_sent_to_the_model_when_switched_off(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeExplainer("tidak dipakai")
    monkeypatch.setattr(answers, "explain_override", model)
    organization.settings = {**organization.settings, "agent": {"read_free_answers": False}}
    await db.flush()
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    replies = await chat.say("kenapa harus nama petani?")
    assert replies[0] == copy.QUESTION_FALLBACK and model.asked == []


async def test_second_report_offers_the_last_farmer_name(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await _answer_everything(chat)
    await chat.tap("submit")
    await chat.say("mulai")
    await chat.share_location()
    assert chat.button("Sama: Pak Slamet") == "same"
    (q3,) = await chat.tap("same")
    assert "3/5" in q3


async def test_rekap_shows_the_workers_own_week(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    (empty,) = await chat.say("rekap")
    assert "belum ada laporan" in empty
    await _answer_everything(chat)
    await chat.tap("submit")
    (week,) = await chat.say("rekap")
    assert "*1* laporan" in week and "*1* di antaranya hari ini" in week
    await chat.say("mulai")
    await chat.share_location()
    (draft,) = await chat.say("rekap")
    assert "Survei Tanaman" in draft and "lanjut" in draft
