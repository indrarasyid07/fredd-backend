"""The AI call log (ai/calls.py, ai/prices.py): what a call costs from the usage the provider
reported, and what is saved for it — only inside a scope, never the prompt or the answer."""

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx2
import openai
import pytest

from app.core.config import settings
from app.modules.ai import calls, prices
from app.modules.ai.models import AiCall

# --- Prices -------------------------------------------------------------------------------------


def test_a_chat_call_costs_its_input_cached_input_and_output() -> None:
    # gpt-5.4-mini: 0.75 in, 0.075 cached, 4.50 out per million tokens.
    spent = prices.cost("gpt-5.4-mini", input_tokens=1000, cached_tokens=200, output_tokens=50)
    assert spent == Decimal("0.000840")  # 800 × 0.75 + 200 × 0.075 + 50 × 4.50, per million


def test_a_transcription_bills_its_audio_tokens_apart() -> None:
    # gpt-4o-mini-transcribe: audio 3.00, text 1.25, output 5.00 per million.
    spent = prices.cost(
        "gpt-4o-mini-transcribe", input_tokens=120, audio_tokens=100, output_tokens=20
    )
    assert spent == Decimal("0.000425")  # 100 × 3 + 20 × 1.25 + 20 × 5


def test_an_unknown_model_or_missing_usage_has_no_cost() -> None:
    assert prices.cost("gemma-4-31b", input_tokens=1000, output_tokens=10) is None
    assert prices.cost("gpt-5.4-mini") is None


@pytest.fixture
def extra_prices(monkeypatch: pytest.MonkeyPatch) -> Any:
    def set_prices(value: str) -> None:
        monkeypatch.setattr(settings, "ai_prices", value)
        prices._extra.cache_clear()

    yield set_prices
    prices._extra.cache_clear()


def test_ai_prices_adds_a_model_billed_by_the_minute_or_by_tokens(extra_prices: Any) -> None:
    extra_prices(
        '{"whisper-large-v3-turbo": {"per_minute": 0.0006},'
        ' "google/gemma-4-31b-it": {"input": 0.10, "output": 0.30}}'
    )
    assert prices.cost("whisper-large-v3-turbo", audio_seconds=30) == Decimal("0.000300")
    assert prices.cost("whisper-large-v3-turbo") is None  # no length known
    spent = prices.cost("google/gemma-4-31b-it", input_tokens=2000, output_tokens=100)
    assert spent == Decimal("0.000230")


def test_ai_prices_that_is_not_json_is_ignored(extra_prices: Any) -> None:
    extra_prices("{not json")
    assert prices.price_of("gpt-5.4-mini") == prices.PRICES["gpt-5.4-mini"]


# --- Usage --------------------------------------------------------------------------------------


def test_chat_usage_reads_the_cached_share() -> None:
    response = SimpleNamespace(
        usage=SimpleNamespace(
            prompt_tokens=900,
            completion_tokens=40,
            prompt_tokens_details=SimpleNamespace(cached_tokens=300),
        )
    )
    assert calls.chat_usage(response) == calls.Usage(900, 300, 40)
    assert calls.chat_usage(SimpleNamespace()) == calls.Usage()


def test_transcription_usage_by_tokens_or_by_time() -> None:
    by_tokens = SimpleNamespace(
        usage=SimpleNamespace(
            type="tokens",
            input_tokens=60,
            output_tokens=12,
            input_token_details=SimpleNamespace(audio_tokens=50),
        )
    )
    assert calls.transcription_usage(by_tokens, 4.0) == calls.Usage(
        input_tokens=60, output_tokens=12, audio_tokens=50, audio_seconds=4.0
    )
    by_time = SimpleNamespace(usage=SimpleNamespace(type="duration", seconds=3.5))
    assert calls.transcription_usage(by_time, 4.0).audio_seconds == 3.5
    assert calls.transcription_usage(SimpleNamespace(), 4.0) == calls.Usage(audio_seconds=4.0)


def test_the_endpoint_is_the_clients_host() -> None:
    client = SimpleNamespace(base_url="https://openrouter.ai/api/v1/")
    assert calls.endpoint_of(client) == "openrouter.ai"
    assert calls.endpoint_of(SimpleNamespace()) == "unknown"


# --- Recording ----------------------------------------------------------------------------------


class _Session:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, row: Any) -> None:
        self.added.append(row)


def _record(status: calls.Status = "ok", error: BaseException | None = None) -> Any:
    return calls.record(
        "answer",
        endpoint="api.openai.com",
        model="gpt-5.4-mini",
        prompt=calls.prompt_version("system prompt", "answer"),
        timer=calls.Timer(),
        status=status,
        usage=calls.Usage(1000, 200, 50),
        error=error,
        fields=["land_area"],
    )


def test_outside_a_scope_nothing_is_saved() -> None:
    assert _record() is None
    assert calls.last_call() is None


def test_inside_a_scope_the_call_is_saved_with_its_cost_and_no_content() -> None:
    session = _Session()
    workspace_id, conversation_id = uuid.uuid4(), uuid.uuid4()
    with calls.scope(session, workspace_id, "chat", conversation_id=conversation_id) as made:  # type: ignore[arg-type]
        first = _record()
        assert calls.last_call() == first
    assert calls.last_call() is None  # the scope is closed
    (row,) = session.added
    assert isinstance(row, AiCall) and made.made == [row.id] == [first]
    assert (row.workspace_id, row.conversation_id, row.origin) == (
        workspace_id, conversation_id, "chat",
    )  # fmt: skip
    assert (row.job, row.model, row.status, row.fields) == (
        "answer", "gpt-5.4-mini", "ok", ["land_area"],
    )  # fmt: skip
    assert row.cost_usd == Decimal("0.000840")
    assert len(row.prompt_version) == 12 and row.latency_ms >= 0


def test_a_failed_call_costs_nothing_and_keeps_only_the_errors_kind() -> None:
    session = _Session()
    request = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
    error = openai.APIConnectionError(request=request)
    with calls.scope(session, uuid.uuid4(), "job"):  # type: ignore[arg-type]
        _record("failed", error)
    (row,) = session.added
    assert row.cost_usd is None
    assert row.error == "APIConnectionError"
