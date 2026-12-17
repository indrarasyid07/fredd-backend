"""The AI call log over the Telegram webhook (ai/calls.py): every model call of a chat is saved
with its usage and cost, and what the worker then did with each value it gave — kept, changed or
rejected — is recorded on it."""

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import answers, speech
from app.modules.ai.answers import OpenAIAnswerReader
from app.modules.ai.models import AiCall
from app.modules.ai.speech import OpenAISpeechToText
from app.modules.conversations import reporting
from app.modules.conversations.models import Message
from app.modules.workspaces.models import Workspace
from tests.api.webhooks.test_telegram_multi_answer_model import _switch_on
from tests.api.webhooks.test_telegram_report_flow import Worker, _conversation, _joined
from tests.api.webhooks.test_telegram_voice_lab import LabChat, _join
from tests.telegram_fixtures import FakeTelegram

SAID = "lahannya pak slamet kira-kira dua hektaran kena hama"
READ = {"farmer_name": "Pak Slamet", "land_area": 2, "condition": "infected"}


class _Completions:
    """The model: the first reply reads the message, any later one finds nothing."""

    def __init__(self, first: dict[str, Any]) -> None:
        self.replies = [first]
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        keys = kwargs["response_format"]["json_schema"]["schema"]["required"]
        values = self.replies.pop(0) if self.replies else {}
        message = SimpleNamespace(
            content=json.dumps({k: values.get(k) for k in keys}), refusal=None
        )
        usage = SimpleNamespace(
            prompt_tokens=1000,
            completion_tokens=50,
            prompt_tokens_details=SimpleNamespace(cached_tokens=200),
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=message)], usage=usage
        )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> _Completions:
    completions = _Completions(READ)
    client = SimpleNamespace(
        base_url="https://api.openai.com/v1/", chat=SimpleNamespace(completions=completions)
    )
    reader = OpenAIAnswerReader(client, "gpt-5.4-mini", "low")  # type: ignore[arg-type]
    monkeypatch.setattr(answers, "sentence_override", reader)
    return completions


@pytest.fixture
def chat(client: AsyncClient, bot: FakeTelegram) -> Worker:
    return Worker(client, bot)


async def _read_together(chat: Worker, db: AsyncSession, organization: Workspace) -> str:
    await _switch_on(db, organization)
    await _joined(chat, db, organization)
    await chat.say("mulai")
    await chat.share_location()
    (confirm,) = await chat.say(SAID)
    assert confirm.startswith("Saya catat:")
    return confirm


async def _calls(db: AsyncSession) -> list[AiCall]:
    rows = (await db.scalars(select(AiCall).order_by(AiCall.occurred_at))).all()
    for row in rows:
        await db.refresh(row)
    return list(rows)


async def test_a_reading_is_saved_with_its_usage_and_cost(
    chat: Worker, db: AsyncSession, organization: Workspace, model: _Completions
) -> None:
    await _read_together(chat, db, organization)
    (call,) = await _calls(db)
    conversation = await _conversation(db)
    assert (call.workspace_id, call.conversation_id) == (organization.id, conversation.id)
    assert (call.origin, call.job, call.status) == ("chat", "sentence", "ok")
    assert (call.endpoint, call.model) == ("api.openai.com", "gpt-5.4-mini")
    assert (call.input_tokens, call.cached_tokens, call.output_tokens) == (1000, 200, 50)
    assert call.cost_usd == Decimal("0.000840")
    assert set(call.fields) == {"farmer_name", "land_area", "condition"}
    assert call.outcomes == {}  # waiting for "Ya"
    # Tagged on the values waiting for "Ya", so the answer can be recorded on the call.
    batch = conversation.state["batch"]["values"]
    assert {tuple(v["calls"]) for v in batch} == {(str(call.id),)}


async def test_confirmed_values_are_kept(
    chat: Worker, db: AsyncSession, organization: Workspace, model: _Completions
) -> None:
    await _read_together(chat, db, organization)
    await chat.tap("batch:yes")
    (call,) = await _calls(db)
    assert call.outcomes == {"farmer_name": "kept", "land_area": "kept", "condition": "kept"}


async def test_a_value_the_worker_says_is_wrong_is_rejected(
    chat: Worker, db: AsyncSession, organization: Workspace, model: _Completions
) -> None:
    await _read_together(chat, db, organization)
    await chat.tap("batch:no")  # "Ada yang salah": which one?
    (call,) = await _calls(db)
    assert call.outcomes == {}  # still deciding
    await chat.tap("batch:fix:land_area")
    await chat.say("3")  # the area asked again: the first decision stays
    (call,) = await _calls(db)
    assert call.outcomes == {"farmer_name": "kept", "land_area": "rejected", "condition": "kept"}


async def test_a_value_answered_differently_is_changed(
    chat: Worker, db: AsyncSession, organization: Workspace, model: _Completions
) -> None:
    await _read_together(chat, db, organization)
    await chat.say("Pak Budi")  # not "Ya": the batch is dropped, read as the open question
    calls = await _calls(db)
    assert calls[0].outcomes == {
        "farmer_name": "changed",
        "land_area": "rejected",
        "condition": "rejected",
    }
    state = (await _conversation(db)).state
    assert state["answers"]["farmer_name"] == "Pak Budi"


async def test_a_dropped_draft_says_nothing_about_the_values(
    chat: Worker, db: AsyncSession, organization: Workspace, model: _Completions
) -> None:
    await _read_together(chat, db, organization)
    await chat.say("batal")
    await chat.tap(chat.button("Ya, batalkan"))
    (call,) = await _calls(db)
    assert set(call.outcomes.values()) == {"dropped"}


# --- Voice notes --------------------------------------------------------------------------------


class _Transcriptions:
    def __init__(self, text: str) -> None:
        self.text = text

    async def create(self, **kwargs: Any) -> Any:
        usage = SimpleNamespace(
            type="tokens",
            input_tokens=70,
            output_tokens=12,
            input_token_details=SimpleNamespace(audio_tokens=50),
        )
        return SimpleNamespace(text=self.text, usage=usage)


async def test_a_voice_notes_transcription_is_saved_with_its_length(
    client: AsyncClient,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lab = LabChat(client, bot)
    transcriptions = _Transcriptions("sampel S-1, pH 7, suhu 25 derajat")
    stt_client = SimpleNamespace(audio=SimpleNamespace(transcriptions=transcriptions))
    stt = OpenAISpeechToText(stt_client, "gpt-4o-mini-transcribe")  # type: ignore[arg-type]
    monkeypatch.setattr(speech, "override", stt)
    await _join(lab, db, organization)
    bot.files["v1"] = b"OggS\x00audio"
    await lab.voice("v1")  # 4 seconds long

    (call,) = await _calls(db)
    assert (call.origin, call.job, call.status) == ("chat", "speech", "ok")
    assert call.conversation_id == (await _conversation(db)).id
    assert (call.audio_tokens, call.audio_seconds) == (50, 4.0)
    assert call.cost_usd == Decimal("0.000235")  # 50 audio × 3 + 20 text × 1.25 + 12 × 5
    note = await db.scalar(select(Message).where(Message.kind == "voice"))
    assert note is not None and note.payload[reporting.AI_CALL] == str(call.id)
