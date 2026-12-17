"""GET /agent/ai-diagnostics: why voice notes or AI reading fail on a server, readable by an
admin without shell access. Keys never appear; the provider's own message does."""

from typing import Any

import httpx2
import openai
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.ai import errors, speech
from app.modules.ai.speech import Transcript
from app.modules.workspaces.models import Workspace
from tests.conftest import add_member, sign_in

URL = "/api/v1/agent/ai-diagnostics"
KEY = "sk-proj-AbCdEf0123456789secret"


def _auth_error() -> openai.AuthenticationError:
    request = httpx2.Request("POST", "https://api.openai.com/v1/audio/transcriptions")
    return openai.AuthenticationError(
        f"Incorrect API key provided: {KEY}.",
        response=httpx2.Response(401, request=request, headers={"x-request-id": "req_1"}),
        body=None,
    )


class _FailingSpeech:
    name = "openai"

    async def transcribe(
        self,
        audio: bytes,
        content_type: str,
        language: str = "id",
        hint: Any = None,
        seconds: Any = None,
    ) -> Transcript:
        raise _auth_error()


class _Speech:
    name = "openai"

    async def transcribe(
        self,
        audio: bytes,
        content_type: str,
        language: str = "id",
        hint: Any = None,
        seconds: Any = None,
    ) -> Transcript:
        assert content_type == "audio/wav" and audio.startswith(b"RIFF")
        return Transcript("", language, self.name)


@pytest.fixture
async def admin_client(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> AsyncClient:
    del db  # Dina is the organization's admin (conftest `organization`)
    return await sign_in(client, "dina@contoh.id", organization.id)


@pytest.fixture(autouse=True)
def _server_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openai_api_key", KEY)
    monkeypatch.setattr(settings, "openai_base_url", "")
    monkeypatch.setattr(settings, "stt_provider", "openai")
    monkeypatch.setattr(settings, "stt_api_key", "gsk_groqkey0123456789")
    monkeypatch.setattr(settings, "stt_base_url", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "stt_model", "whisper-large-v3")


async def test_shows_the_settings_without_keys(admin_client: AsyncClient) -> None:
    response = await admin_client.get(URL)
    assert response.status_code == 200
    config = response.json()["data"]["config"]
    assert config["openai_api_key"] == "openai" and config["stt_api_key"] == "groq"
    assert config["stt_endpoint"] == "api.groq.com" and config["llm_endpoint"] == "api.openai.com"
    assert config["stt_model"] == "whisper-large-v3"
    assert KEY not in response.text and "gsk_groqkey" not in response.text


async def test_a_failed_transcription_is_listed_with_the_providers_message(
    admin_client: AsyncClient,
) -> None:
    await errors.record("speech", _auth_error())
    (entry,) = (await admin_client.get(URL)).json()["data"]["errors"]
    assert entry["job"] == "speech" and entry["status"] == 401
    assert entry["error"] == "AuthenticationError" and entry["request_id"] == "req_1"
    assert entry["endpoint"] == "api.groq.com" and entry["model"] == "whisper-large-v3"
    assert "Incorrect API key provided" in entry["message"] and KEY not in entry["message"]


async def test_speech_check_reports_the_live_failure(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(speech, "override", _FailingSpeech())
    (result,) = (await admin_client.get(URL, params={"check": "speech"})).json()["data"]["checks"]
    assert result["check"] == "speech" and result["ok"] is False
    assert result["error"]["status"] == 401 and KEY not in str(result)


async def test_speech_check_passes_on_silence(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(speech, "override", _Speech())
    (result,) = (await admin_client.get(URL, params={"check": "speech"})).json()["data"]["checks"]
    assert result["ok"] is True and "no speech" in result["result"]


async def test_admins_only(client: AsyncClient, db: AsyncSession, organization: Workspace) -> None:
    await add_member(db, organization.id, email="rani@contoh.id", role="reviewer")
    reviewer = await sign_in(client, "rani@contoh.id", organization.id)
    assert (await reviewer.get(URL)).status_code == 403


def test_scrub_hides_every_key_shape() -> None:
    text = "keys sk-proj-abc123def456 sk-or-v1-abcdef123456 gsk_abcdef123456 Bearer tok.en"
    assert errors.scrub(text) == "keys *** *** *** ***"
