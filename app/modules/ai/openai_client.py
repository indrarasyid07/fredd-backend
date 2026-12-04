"""The OpenAI clients the ai module shares: one for answer reading and photo checks, one for
speech to text (the same endpoint unless `STT_API_KEY` / `STT_BASE_URL` point elsewhere).

The settings decide which features call it (`LLM_PROVIDER`, `STT_PROVIDER`); this only builds
the client once per process from `OPENAI_API_KEY` (and `OPENAI_BASE_URL` for Azure or another
compatible endpoint). Short timeout and one retry: these calls sit in the chat's path.
"""

import openai

from app.core.config import settings

_client: openai.AsyncOpenAI | None = None
_stt_client: openai.AsyncOpenAI | None = None


def get_client() -> openai.AsyncOpenAI | None:
    """The shared client, or None when no API key is set."""
    global _client
    if not settings.openai_api_key:
        return None
    if _client is None:
        _client = openai.AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url or None,
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
        )
    return _client


def get_stt_client() -> openai.AsyncOpenAI | None:
    """The client for speech to text: its own endpoint when `STT_API_KEY` is set, otherwise the
    shared client. None when neither key is set."""
    global _stt_client
    if not settings.stt_api_key:
        return get_client()
    if _stt_client is None:
        _stt_client = openai.AsyncOpenAI(
            api_key=settings.stt_api_key,
            base_url=settings.stt_base_url or None,
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
        )
    return _stt_client
