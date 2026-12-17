"""Jawab sekaligus, phase 2, over the Telegram webhook (multi-answer-chat.md): a language model
reads a long message once, and a message sent before choosing among several topics is read for
the topic chosen."""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import answers
from app.modules.conversations.models import Conversation
from app.modules.forms.schemas import FormDefinition
from app.modules.join_codes.models import JoinCode
from app.modules.workspaces.models import Workspace
from tests.api.webhooks.test_telegram_join import _dashed, _topic
from tests.api.webhooks.test_telegram_report_flow import Worker, _conversation, _joined
from tests.telegram_fixtures import FakeTelegram


@pytest.fixture
def chat(client: AsyncClient, bot: FakeTelegram) -> Worker:
    return Worker(client, bot)


class FakeSentenceReader:
    name = "fake"

    def __init__(self, values: dict[str, str]) -> None:
        self.values = values
        self.read: list[tuple[tuple[str, ...], str, str | None]] = []

    async def read_sentence(
        self,
        definition: FormDefinition,
        keys: Any,
        said: str,
        *,
        today: Any,
        asked: str | None = None,
    ) -> dict[str, str]:
        self.read.append((tuple(keys), said, asked))
        return {k: v for k, v in self.values.items() if k in keys}


async def _switch_on(db: AsyncSession, organization: Workspace) -> None:
    organization.settings = {**organization.settings, "agent": {"multi_answers": True}}
    await db.flush()


async def test_a_long_message_is_read_once_by_the_model(
    chat: Worker,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = FakeSentenceReader(
        {"farmer_name": "Pak Slamet", "land_area": "2", "condition": "infected"}
    )
    monkeypatch.setattr(answers, "sentence_override", model)
    await _switch_on(db, organization)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    said = "lahannya pak slamet kira-kira dua hektaran kena hama"
    (confirm,) = await chat.say(said)
    assert model.read == [(("farmer_name", "land_area", "condition"), said, "farmer_name")]
    assert bot.typed  # "typing…" while the model reads
    assert confirm == (
        "Saya catat:\n"
        "• Nama petani: *Pak Slamet*\n"
        "• Luas lahan: *2 ha*\n"
        "• Kondisi tanaman: *Terserang*\n"
        "Betul?"
    )
    await chat.tap(chat.button("Ya, betul"))
    state = (await _conversation(db)).state
    assert state["answers"]["farmer_name"] == "Pak Slamet"
    assert state["answers"]["condition"] == "infected"


async def test_a_message_the_rules_read_whole_never_calls_the_model(
    chat: Worker, db: AsyncSession, organization: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeSentenceReader({})
    monkeypatch.setattr(answers, "sentence_override", model)
    await _switch_on(db, organization)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    (confirm,) = await chat.say("Pak Slamet, 2 ha, terserang")
    assert confirm.startswith("Saya catat:")
    assert model.read == []


async def _two_topics(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> tuple[JoinCode, JoinCode]:
    first = await _joined(chat, db, organization)
    second = await _topic(db, organization, "Survei Kedua")
    await chat.say(_dashed(second))  # added, and now the active topic
    return first, second


async def _state_of(db: AsyncSession, code: JoinCode) -> dict[str, Any]:
    conversation = await db.scalar(select(Conversation).where(Conversation.form_id == code.form_id))
    assert conversation is not None
    await db.refresh(conversation)
    return conversation.state


async def _just_submitted(db: AsyncSession, code: JoinCode) -> None:
    conversation = await db.scalar(select(Conversation).where(Conversation.form_id == code.form_id))
    assert conversation is not None
    conversation.state = {"status": "submitted", "topic_id": str(code.form_id)}
    await db.flush()


async def test_with_an_active_topic_the_message_starts_its_report(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _switch_on(db, organization)
    _, second = await _two_topics(chat, db, organization)
    (opening,) = await chat.say("Pak Slamet, 2 ha, terserang")
    assert opening.startswith("Halo Kak Budi! Kita isi laporan *Survei Kedua* ya.\n\nSaya catat:")
    assert (await _state_of(db, second))["batch"] is not None


async def test_the_message_waits_for_the_topic_and_is_read_for_it(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _switch_on(db, organization)
    first, second = await _two_topics(chat, db, organization)
    await _just_submitted(db, second)
    assert await chat.say("lapor lagi, 3 ha sehat") == ["Mau lapor yang mana?"]
    (opening,) = await chat.tap(f"topic:{first.form_id}")
    assert opening == (
        "Halo Kak Budi! Kita isi laporan *Survei Tanaman* ya.\n\n"
        "Saya catat:\n• Luas lahan: *3 ha*\n• Kondisi tanaman: *Sehat*\nBetul?"
    )
    assert (await _state_of(db, first))["held_text"] is None
    left = await _state_of(db, second)
    assert left["status"] == "idle" and left.get("held_text") is None


async def test_the_message_waits_for_the_same_topic_too(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    await _switch_on(db, organization)
    _, second = await _two_topics(chat, db, organization)
    await _just_submitted(db, second)
    await chat.say("lapor lagi, 3 ha sehat")
    (opening,) = await chat.tap(f"topic:{second.form_id}")
    assert "*Survei Kedua*" in opening and "• Luas lahan: *3 ha*" in opening


async def test_switched_off_the_message_is_not_kept(
    chat: Worker, db: AsyncSession, organization: Workspace
) -> None:
    first, second = await _two_topics(chat, db, organization)
    await _just_submitted(db, second)
    (saved,) = await chat.say("lapor lagi, 3 ha sehat")
    assert "sudah tersimpan" in saved
