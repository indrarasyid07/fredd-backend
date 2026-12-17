"""Every call to a language or speech model, saved as a row (`ai_calls`) with its cost, speed and
result, and later what the worker did with the values it gave.

The callers that know whose call it is open a scope: the chat (`conversations.reporting` and the
voice note's transcription), the test chat in Pengaturan agent, and the photo-check job. The model
code (`ai.answers`, `ai.speech`, `ai.vision`) records into the scope it runs in, through the
scope's own database session, so a call is saved with the chat's transaction. A call outside any
scope (the AI diagnostics check) is only logged.

Nothing said or answered is kept: the job, the model, the usage, the field keys, and for a value
the worker was asked to confirm, whether it was kept (`conversations.reporting._ai_outcomes`).
"""

import contextvars
import hashlib
import logging
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import prices
from app.modules.ai.models import AiCall

logger = logging.getLogger(__name__)

Job = Literal["answer", "sentence", "photo_read", "explain", "reply_check", "speech", "photo_check"]
Origin = Literal["chat", "test", "job"]
Status = Literal["ok", "refused", "invalid", "failed"]
Outcome = Literal["kept", "changed", "rejected", "dropped"]


@dataclass
class Scope:
    db: AsyncSession
    workspace_id: uuid.UUID
    origin: Origin
    conversation_id: uuid.UUID | None = None
    report_id: uuid.UUID | None = None
    # Ids of the calls made in this scope, oldest first.
    made: list[uuid.UUID] = field(default_factory=list)


_scope: contextvars.ContextVar[Scope | None] = contextvars.ContextVar("ai_call_scope", default=None)


@contextmanager
def scope(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    origin: Origin,
    *,
    conversation_id: uuid.UUID | None = None,
    report_id: uuid.UUID | None = None,
) -> Iterator[Scope]:
    """Calls made inside are saved for this organization (and chat or report)."""
    current = Scope(db, workspace_id, origin, conversation_id, report_id)
    token = _scope.set(current)
    try:
        yield current
    finally:
        _scope.reset(token)


def last_call() -> uuid.UUID | None:
    """The id of the latest call saved in the current scope."""
    current = _scope.get()
    return current.made[-1] if current and current.made else None


def prompt_version(*parts: str) -> str:
    """Which wording of the instructions was sent: 12 hex digits of their SHA-256."""
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:12]


def endpoint_of(client: object) -> str:
    """The host a provider's client sends to ("api.openai.com")."""
    text = str(getattr(client, "base_url", None) or "")
    return (urlparse(text).netloc or text or "unknown")[:100]


@dataclass
class Usage:
    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    audio_tokens: int | None = None
    audio_seconds: float | None = None


def chat_usage(response: Any) -> Usage:
    """Usage of a Chat Completions response (tokens, the cached share of the input)."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return Usage()
    details = getattr(usage, "prompt_tokens_details", None)
    return Usage(
        input_tokens=getattr(usage, "prompt_tokens", None),
        cached_tokens=getattr(details, "cached_tokens", None) if details else None,
        output_tokens=getattr(usage, "completion_tokens", None),
    )


def transcription_usage(result: Any, audio_seconds: float | None) -> Usage:
    """Usage of a transcription: tokens (the audio's share apart), or seconds for a model billed
    by time. `audio_seconds` (the chat's own figure for the recording) when the provider gives
    neither."""
    usage = getattr(result, "usage", None)
    kind = getattr(usage, "type", None)
    if kind == "tokens":
        details = getattr(usage, "input_token_details", None)
        return Usage(
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            audio_tokens=getattr(details, "audio_tokens", None) if details else None,
            audio_seconds=audio_seconds,
        )
    if kind == "duration":
        return Usage(audio_seconds=float(getattr(usage, "seconds", 0) or 0) or audio_seconds)
    return Usage(audio_seconds=audio_seconds)


class Timer:
    def __init__(self) -> None:
        self._started = time.monotonic()

    @property
    def ms(self) -> int:
        return round((time.monotonic() - self._started) * 1000)


def record(
    job: Job,
    *,
    endpoint: str,
    model: str,
    prompt: str,
    timer: Timer,
    status: Status,
    usage: Usage | None = None,
    error: BaseException | None = None,
    fields: Sequence[str] = (),
) -> uuid.UUID | None:
    """Save one call in the current scope; its id, or None outside any scope."""
    usage = usage or Usage()
    # A call that got no reply is not billed.
    spent = (
        None
        if status == "failed"
        else prices.cost(
            model,
            input_tokens=usage.input_tokens,
            cached_tokens=usage.cached_tokens,
            output_tokens=usage.output_tokens,
            audio_tokens=usage.audio_tokens,
            audio_seconds=usage.audio_seconds,
        )
    )
    logger.info(
        "ai %s %s %s in %d ms, %s in / %s out tokens, $%s",
        job, model, status, timer.ms, usage.input_tokens, usage.output_tokens, spent,
    )  # fmt: skip
    current = _scope.get()
    if current is None:
        return None
    row = AiCall(
        id=uuid.uuid7(),
        workspace_id=current.workspace_id,
        conversation_id=current.conversation_id,
        report_id=current.report_id,
        origin=current.origin,
        job=job,
        endpoint=endpoint,
        model=model[:100],
        prompt_version=prompt,
        status=status,
        error=_error(error),
        latency_ms=timer.ms,
        input_tokens=usage.input_tokens,
        cached_tokens=usage.cached_tokens,
        output_tokens=usage.output_tokens,
        audio_tokens=usage.audio_tokens,
        audio_seconds=usage.audio_seconds,
        cost_usd=spent,
        fields=list(fields),
        outcomes={},
    )
    current.db.add(row)
    current.made.append(row.id)
    return row.id


def _error(error: BaseException | None) -> str | None:
    """The error's class and HTTP status, never its message (it may quote the request)."""
    if error is None:
        return None
    status = getattr(error, "status_code", None)
    return f"{type(error).__name__}{f' {status}' if status else ''}"[:200]


async def decide(db: AsyncSession, decisions: dict[uuid.UUID, dict[str, Outcome]]) -> None:
    """What the worker did with each value a call gave, by call and field key. A decision
    already recorded for a field stays."""
    for call_id, by_field in decisions.items():
        row = await db.get(AiCall, call_id)
        if row is None:
            continue
        row.outcomes = {**by_field, **(row.outcomes or {})}
