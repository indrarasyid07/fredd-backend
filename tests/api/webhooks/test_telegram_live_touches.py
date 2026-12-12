"""Live-chat touches on the webhook (roadmap 12.7): a question answered by the language model,
the last report's answer one tap away, and "rekap"."""

from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import answers
from app.modules.audit.models import AuditLog
from app.modules.conversations.engine import copy
from app.modules.extension_workers.models import ChatContext, ExtensionWorker, FormAssignment
from app.modules.forms.models import Form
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


class FakeChecker:
    def __init__(self, kind: str | None) -> None:
        self.kind = kind
        self.asked: list[str] = []
        self.briefs: list[str] = []

    async def reply_kind(
        self, field: FieldDefinition, said: str, *, topic: str, context: str = ""
    ) -> str | None:
        self.asked.append(said)
        self.briefs.append(context)
        return self.kind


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


async def test_wait_the_rules_miss_is_read_from_the_question(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeChecker("wait")
    monkeypatch.setattr(answers, "kind_override", model)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    assert await chat.say("lagi di jalan nanti saya kabari") == [copy.WAIT_OK]
    assert model.asked == ["lagi di jalan nanti saya kabari"]
    # Still on the farmer's name; the next reply is read against the question too.
    model.kind = "answer"
    assert "3/5" in (await chat.say("Pak Slamet"))[0]
    assert model.asked == ["lagi di jalan nanti saya kabari", "Pak Slamet"]


async def test_wrong_answer_after_a_test_message_is_still_doubted(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeChecker("chatter")
    monkeypatch.setattr(answers, "kind_override", model)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    replies = await chat.say("test")
    assert replies[0] == copy.NOT_AN_ANSWER and "2/5" in replies[-1]
    model.kind = "wrong"
    replies = await chat.say("parfum")
    assert replies[0] == copy.not_this_answer("parfum", "Nama petani") and "2/5" in replies[-1]
    assert model.asked == ["test", "parfum"]


async def test_wrong_kind_of_answer_is_kept_when_sent_again(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeChecker("wrong")
    monkeypatch.setattr(answers, "kind_override", model)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    replies = await chat.say("parfum")
    assert replies[0] == copy.not_this_answer("parfum", "Nama petani") and "2/5" in replies[-1]
    # Sent again, it is kept: the worker knows best.
    assert "3/5" in (await chat.say("parfum"))[0]
    assert model.asked == ["parfum"]


async def test_model_judges_the_reply_with_what_the_form_is_for(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeChecker("answer")
    monkeypatch.setattr(answers, "kind_override", model)
    await _joined(chat, db, organization)
    form = (await db.execute(select(Form).where(Form.workspace_id == organization.id))).scalar_one()
    form.description = "Pemantauan ternak sapi dan kambing di desa binaan."
    form.settings = {**form.settings, "commodities": ["Sapi", "Kambing"]}
    await db.flush()
    await chat.say("mulai")
    await chat.share_location()
    await chat.say("Pak Slamet")
    await chat.say("1,5")
    brief = model.briefs[0]
    assert "Form purpose: Pemantauan ternak sapi dan kambing" in brief
    assert "Commodities: Sapi, Kambing" in brief
    assert "Questions in this form: Lokasi lahan; Nama petani" in brief


@pytest.mark.parametrize("kind", ["answer", None])  # None: the model failed
async def test_answer_stays_when_the_model_reads_it_as_one(
    chat: Worker,
    db: AsyncSession,
    organization: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    kind: str | None,
) -> None:
    model = FakeChecker(kind)
    monkeypatch.setattr(answers, "kind_override", model)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    assert "3/5" in (await chat.say("Pak Slamet"))[0]
    assert model.asked == ["Pak Slamet"]


async def test_replies_are_not_checked_when_switched_off(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeChecker("wait")
    monkeypatch.setattr(answers, "kind_override", model)
    organization.settings = {**organization.settings, "agent": {"read_free_answers": False}}
    await db.flush()
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    assert "3/5" in (await chat.say("lagi di jalan nanti saya kabari"))[0]
    assert model.asked == []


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


# --- "stop" is not the opt-out; coming back after "berhenti" ------------------------------------


async def test_stop_mid_report_cancels_the_report_not_the_topic(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    assert await chat.say("stop") == [copy.CANCEL_CONFIRM]
    assert await chat.tap("cancel:yes") == [copy.DRAFT_CANCELLED]
    assert await db.scalar(select(FormAssignment.status)) == "active"
    assert "1/5" in (await chat.say("mulai"))[0]


async def test_stop_without_a_report_says_how_to_opt_out(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    assert await chat.say("keluar") == [copy.STOP_HINT]
    assert await db.scalar(select(FormAssignment.status)) == "active"


async def test_mulai_after_berhenti_brings_the_topic_back(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await chat.say("berhenti")
    assert await chat.tap("stop:yes") == [copy.STOPPED]
    assert await db.scalar(select(FormAssignment.status)) == "left"
    assert await chat.say("halo") == [copy.JOIN_FIRST]  # still stopped until they say so

    (opening,) = await chat.say("mulai")
    assert "Survei Tanaman" in opening and "1/5" in opening
    assert await db.scalar(select(FormAssignment.status)) == "active"
    assert await db.scalar(select(ChatContext.active_assignment_id)) is not None
    came_back = select(func.count()).where(AuditLog.action == "extension_worker.came_back")
    assert await db.scalar(came_back) == 1


async def test_no_comeback_once_the_admin_blocked_them(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _joined(chat, db, organization)
    await chat.say("berhenti")
    await chat.tap("stop:yes")
    worker = await db.scalar(select(ExtensionWorker))
    assert worker is not None
    worker.status = "blocked"
    await db.commit()
    assert await chat.say("mulai") == [copy.JOIN_FIRST]
    assert await db.scalar(select(FormAssignment.status)) == "left"
