"""Failed AI provider calls, kept where an admin can read them (`ai:errors` in Redis, the last
50, a week; shown by `GET /agent/ai-diagnostics`). API keys never leave the server: a key is shown
only as its kind, and anything shaped like a key is scrubbed from provider messages."""

import datetime as dt
import json
import logging
import re
from typing import Literal
from urllib.parse import urlparse

import openai
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis import redis
from app.core.time import now_utc

logger = logging.getLogger(__name__)

ERRORS_KEY = "ai:errors"
MAX_ERRORS = 50
ERRORS_TTL_SECONDS = 7 * 24 * 3600

# voice_download: Telegram's file download; media_storage: copying a chat file to storage.
Job = Literal["speech", "voice_download", "media_storage", "answers", "photo_check"]

# sk-..., sk-proj-..., sk-or-v1-..., gsk_..., Bearer tokens.
_SECRET = re.compile(r"(sk-[A-Za-z0-9_\-*]{6,}|gsk_[A-Za-z0-9*]{6,}|Bearer\s+\S+)")


class AiError(BaseModel):
    at: dt.datetime
    job: Job
    # What was called: the endpoint's host and the model ("" for downloads and storage).
    endpoint: str
    model: str
    error: str  # exception class, e.g. AuthenticationError
    status: int | None = None  # the provider's HTTP status
    message: str
    request_id: str | None = None


def host(base_url: str) -> str:
    """The endpoint's host: what a key goes to. Empty = the OpenAI default."""
    if not base_url:
        return "api.openai.com"
    return urlparse(base_url).netloc or base_url


def key_kind(key: str) -> str:
    if not key:
        return "missing"
    if key.startswith("sk-or-"):
        return "openrouter"
    if key.startswith("gsk_"):
        return "groq"
    if key.startswith("sk-"):
        return "openai"
    return "other"


def scrub(text: str) -> str:
    return _SECRET.sub("***", text)[:500]


def _endpoint(job: Job) -> tuple[str, str]:
    if job == "voice_download":
        return "api.telegram.org", ""
    if job == "media_storage":
        from app.modules.conversations.media import storage_host  # no import cycle at load

        return storage_host(), ""
    if job == "speech":
        return host(settings.stt_base_url or settings.openai_base_url), settings.stt_model
    if job == "photo_check":
        model = settings.llm_photo_check_model or settings.llm_model
        return host(settings.openai_base_url), model
    return host(settings.openai_base_url), settings.llm_model


def describe_error(job: Job, exc: BaseException) -> AiError:
    endpoint, model = _endpoint(job)
    status = exc.status_code if isinstance(exc, openai.APIStatusError) else None
    request_id = exc.request_id if isinstance(exc, openai.APIStatusError) else None
    message = exc.message if isinstance(exc, openai.APIError) else str(exc)
    return AiError(
        at=now_utc(),
        job=job,
        endpoint=endpoint,
        model=model,
        error=type(exc).__name__,
        status=status,
        message=scrub(message or type(exc).__name__),
        request_id=request_id,
    )


async def record(job: Job, exc: BaseException) -> None:
    """Keep a failed call for the diagnostics page. Never raises: the chat comes first."""
    entry = describe_error(job, exc)
    logger.warning(
        "ai %s failed: %s %s %s (%s %s)",
        job, entry.error, entry.status or "", entry.message, entry.endpoint, entry.model,
    )  # fmt: skip
    try:
        async with redis.pipeline(transaction=False) as pipe:
            pipe.lpush(ERRORS_KEY, entry.model_dump_json())
            pipe.ltrim(ERRORS_KEY, 0, MAX_ERRORS - 1)
            pipe.expire(ERRORS_KEY, ERRORS_TTL_SECONDS)
            await pipe.execute()
    except RedisError:
        logger.warning("ai error not recorded: redis unavailable")


async def recent_errors() -> list[AiError]:
    try:
        raw = await redis.lrange(ERRORS_KEY, 0, MAX_ERRORS - 1)
    except RedisError:
        return []
    out: list[AiError] = []
    for item in raw:
        try:
            out.append(AiError.model_validate(json.loads(item)))
        except ValueError:
            continue
    return out
