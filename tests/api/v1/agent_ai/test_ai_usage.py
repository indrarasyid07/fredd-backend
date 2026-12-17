"""GET /agent/ai-usage: the organization's AI call log summed up — cost (the test chat apart),
cost per report, speed and failures per job, what workers did with the answers, cost per model."""

import datetime as dt
import json
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.ai import answers
from app.modules.ai.answers import OpenAIAnswerReader
from app.modules.ai.models import AiCall
from app.modules.workspaces.models import Workspace
from tests.api.v1.forms.test_test_sessions import SURVEY, _draft
from tests.api.v1.forms.test_test_sessions import URL as FORMS
from tests.api.webhooks.test_telegram_report_flow import Worker, _answer_everything, _joined
from tests.conftest import add_member, sign_in
from tests.telegram_fixtures import FakeTelegram

URL = "/api/v1/agent/ai-usage"


def _call(workspace: Workspace, **values: Any) -> AiCall:
    row: dict[str, Any] = {
        "id": uuid.uuid7(),
        "workspace_id": workspace.id,
        "occurred_at": now_utc(),
        "origin": "chat",
        "job": "answer",
        "endpoint": "api.openai.com",
        "model": "gpt-5.4-mini",
        "prompt_version": "0123456789ab",
        "status": "ok",
        "latency_ms": 100,
        "input_tokens": 1000,
        "output_tokens": 50,
        "cost_usd": Decimal("0.001"),
        "fields": [],
        "outcomes": {},
    }
    return AiCall(**(row | values))


@pytest.fixture
async def admin(client: AsyncClient, organization: Workspace) -> AsyncClient:
    return await sign_in(client, "dina@contoh.id", organization.id)


async def test_the_log_is_summed_per_job_and_model(
    client: AsyncClient,
    bot: FakeTelegram,
    db: AsyncSession,
    organization: Workspace,
) -> None:
    chat = Worker(client, bot)
    await _joined(chat, db, organization)
    await _answer_everything(chat)
    await chat.tap("submit")  # one report made in a chat

    db.add_all(
        [
            _call(organization, outcomes={"land_area": "kept", "condition": "rejected"}),
            _call(
                organization,
                latency_ms=300,
                cost_usd=Decimal("0.003"),
                outcomes={"farmer_name": "kept", "pest": "dropped"},
            ),  # fmt: skip
            _call(
                organization,
                status="failed",
                latency_ms=5000,
                cost_usd=None,
                input_tokens=None,
                output_tokens=None,
            ),  # fmt: skip
            _call(
                organization,
                job="speech",
                model="whisper-large-v3-turbo",
                endpoint="api.groq.com",
                latency_ms=800,
                cost_usd=None,
                input_tokens=None,
                output_tokens=None,
                audio_seconds=4.0,
                outcomes={"ph": "changed"},
            ),  # fmt: skip
            _call(organization, origin="test", job="sentence", cost_usd=Decimal("0.002")),
            _call(organization, occurred_at=now_utc() - dt.timedelta(days=40)),  # too old
        ]
    )
    await db.flush()
    admin = await sign_in(client, "dina@contoh.id", organization.id)

    data = (await admin.get(URL)).json()["data"]
    assert data["days"] == 30
    assert data["totals"] == {
        "calls": 5,
        "failed": 1,
        "cost_usd": 0.004,
        "test_cost_usd": 0.002,
        "input_tokens": 3000,
        "output_tokens": 150,
        "audio_seconds": 4.0,
        "reports": 1,
        "cost_per_report_usd": 0.004,
        "unpriced_calls": 1,  # Whisper on Groq: no price until AI_PRICES gives one
    }
    assert data["outcomes"] == {
        "kept": 2, "changed": 1, "rejected": 1, "dropped": 1, "accepted_pct": 50,
    }  # fmt: skip
    answer, sentence, speech = data["jobs"]
    assert answer == {
        "job": "answer",
        "calls": 3,
        "failed": 1,
        "median_latency_ms": 200,  # of the answered calls
        "cost_usd": 0.004,
        "outcomes": {"kept": 2, "changed": 0, "rejected": 1, "dropped": 1, "accepted_pct": 67},
    }
    assert (speech["job"], speech["median_latency_ms"]) == ("speech", 800)
    assert (sentence["job"], sentence["cost_usd"]) == ("sentence", 0.002)
    assert data["models"] == [
        {"model": "gpt-5.4-mini", "endpoint": "api.openai.com", "calls": 4, "cost_usd": 0.006,
         "unpriced_calls": 0},
        {"model": "whisper-large-v3-turbo", "endpoint": "api.groq.com", "calls": 1,
         "cost_usd": 0.0, "unpriced_calls": 1},
    ]  # fmt: skip

    week = (await admin.get(URL, params={"days": 7})).json()["data"]
    assert week["totals"]["calls"] == 5
    assert (await admin.get(URL, params={"days": 0})).status_code == 422


async def test_an_empty_log(admin: AsyncClient) -> None:
    data = (await admin.get(URL)).json()["data"]
    assert data["totals"]["calls"] == 0 and data["totals"]["cost_per_report_usd"] is None
    assert data["outcomes"]["accepted_pct"] is None
    assert data["jobs"] == [] and data["models"] == []


async def test_only_admins(client: AsyncClient, db: AsyncSession, organization: Workspace) -> None:
    await add_member(db, organization.id, email="rani@contoh.id", role="reviewer")
    reviewer = await sign_in(client, "rani@contoh.id", organization.id)
    assert (await reviewer.get(URL)).status_code == 403


# --- The test chat ------------------------------------------------------------------------------


class _Completions:
    async def create(self, **kwargs: Any) -> Any:
        keys = kwargs["response_format"]["json_schema"]["schema"]["required"]
        read = {"luas": 2.5, "kondisi": "sehat"}
        message = SimpleNamespace(content=json.dumps({k: read.get(k) for k in keys}), refusal=None)
        usage = SimpleNamespace(prompt_tokens=800, completion_tokens=20, prompt_tokens_details=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=message)], usage=usage
        )


async def test_the_test_chats_calls_are_logged_as_tests(
    admin: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    reader = OpenAIAnswerReader(client, "gpt-5.4-mini", "low")  # type: ignore[arg-type]
    monkeypatch.setattr(answers, "sentence_override", reader)
    form_id = await _draft(admin, SURVEY)
    assert (await admin.post(f"{FORMS}/{form_id}/publish")).status_code == 200
    stored = (await admin.get("/api/v1/agent/settings")).json()["data"]
    settings = {
        k: v
        for k, v in stored.items()
        if k not in ("updated_at", "ai_available", "voice_available")
    }
    settings["multi_answers"] = True
    said = "lahannya kurang lebih dua hektaran lebih sedikit, kondisinya bagus"
    body = {"form_id": form_id, "settings": settings,
            "messages": [{"text": "mulai"}, {"text": said}]}  # fmt: skip
    assert (await admin.post("/api/v1/agent/test", json=body)).status_code == 200

    call = await db.scalar(select(AiCall))
    assert call is not None
    assert (call.origin, call.job, call.conversation_id) == ("test", "sentence", None)
    totals = (await admin.get(URL)).json()["data"]["totals"]
    assert totals["cost_usd"] == 0 and totals["test_cost_usd"] == 0.00069
