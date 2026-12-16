"""Why the AI parts fail on a server, readable without shell access: the server's AI settings
(keys only as their kind), the recent failed calls (`errors.py`), and optional live calls that
prove a fix. Served by `GET /agent/ai-diagnostics` (admin)."""

import datetime as dt
import io
import time
import wave
from typing import Literal

from pydantic import BaseModel

from app.core.config import settings
from app.modules.ai import answers, speech
from app.modules.ai.errors import AiError, Job, describe_error, host, key_kind, recent_errors
from app.modules.forms.schemas import FieldDefinition

Check = Literal["speech", "llm"]


class AiConfig(BaseModel):
    """The server's AI settings, keys shown only as their kind."""

    environment: str
    llm_provider: str
    llm_model: str
    llm_endpoint: str
    openai_api_key: str  # missing / openai / openrouter / groq / other
    stt_provider: str
    stt_model: str
    stt_endpoint: str
    stt_api_key: str  # as above, or "uses OPENAI_API_KEY"
    # Whether voice notes answer any question (a real speech provider is set up).
    transcribes_every_voice_note: bool


class CheckResult(BaseModel):
    check: Check
    ok: bool
    seconds: float
    result: str | None = None
    error: AiError | None = None


class AiDiagnosticsOut(BaseModel):
    config: AiConfig
    # Newest first.
    errors: list[AiError]
    checks: list[CheckResult]


def config() -> AiConfig:
    return AiConfig(
        environment=settings.environment,
        llm_provider=settings.llm_provider,
        llm_model=settings.llm_model,
        llm_endpoint=host(settings.openai_base_url),
        openai_api_key=key_kind(settings.openai_api_key),
        stt_provider=settings.stt_provider,
        stt_model=settings.stt_model,
        stt_endpoint=host(settings.stt_base_url or settings.openai_base_url),
        stt_api_key=(
            key_kind(settings.stt_api_key) if settings.stt_api_key else "uses OPENAI_API_KEY"
        ),
        transcribes_every_voice_note=speech.transcribes_every_voice_note(),
    )


def _silence_wav(seconds: float = 1.0, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


_NUMBER_FIELD = FieldDefinition.model_validate(
    {
        "key": "head_count",
        "type": "number",
        "label": "Jumlah ternak",
        "question": "Berapa ekor ternaknya?",
        "unit": "ekor",
    }
)


async def _check(check: Check) -> CheckResult:
    """One live call with the server's settings. Silence for speech: the call proves the key,
    endpoint and model; the words do not matter. "selusin" for the language model: 12."""
    started = time.monotonic()
    job: Job = "speech" if check == "speech" else "answers"
    try:
        if check == "speech":
            transcript = await speech.get_speech_to_text().transcribe(_silence_wav(), "audio/wav")
            result: str | None = transcript.text or "(no speech, as expected for silence)"
        else:
            reader = answers.get_answer_reader()
            if reader is None:
                raise RuntimeError("LLM_PROVIDER is not openai or OPENAI_API_KEY is empty")
            result = await reader.read(_NUMBER_FIELD, "selusin", today=dt.date.today())
            if result is None:
                raise RuntimeError("the model read nothing (see the errors list for the call)")
    except Exception as exc:  # report it, whatever it is
        return CheckResult(
            check=check,
            ok=False,
            seconds=round(time.monotonic() - started, 2),
            error=describe_error(job, exc),
        )
    return CheckResult(
        check=check, ok=True, seconds=round(time.monotonic() - started, 2), result=result
    )


async def diagnose(checks: list[Check]) -> AiDiagnosticsOut:
    results = [await _check(c) for c in dict.fromkeys(checks)]
    return AiDiagnosticsOut(config=config(), errors=await recent_errors(), checks=results)
