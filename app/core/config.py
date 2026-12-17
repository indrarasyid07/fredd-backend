import re
from functools import cached_property
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "staging", "production"] = "development"
    database_url: str
    redis_url: str

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, url: str) -> str:
        """Accept the plain URL that Neon and Vercel hand out and turn it into the asyncpg form."""
        url = re.sub(r"^postgres(ql)?(\+\w+)?://", "postgresql+asyncpg://", url)
        if "sslmode=" in url or "channel_binding=" in url:
            url = re.sub(r"[?&](sslmode|channel_binding)=[^&]*", "", url)
            url += ("&" if "?" in url else "?") + "ssl=require"
        return url

    # Public URL of the web app; requests that change data must come from this origin.
    app_base_url: str = "http://localhost:3000"
    # Extra origins accepted by the CSRF check, comma separated (e.g. the Docker Caddy port).
    allowed_origins: str = ""

    session_ttl_days: int = 30

    # Outgoing mail. Without smtp_host, development logs the message (and its link) instead.
    smtp_host: str = ""
    smtp_port: int = 587  # STARTTLS
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "Fluctuz <no-reply@fluctuz.id>"

    # Google sign-in. Empty id = the feature is off and the button answers "unavailable".
    google_client_id: str = ""
    google_client_secret: str = ""

    # Run queued jobs in the calling process instead of a worker (tests, quick local runs).
    queue_inline: bool = False

    # The platform's shared bots (B-048), shown with join codes. Empty = no share links yet.
    telegram_bot_username: str = ""  # without @, e.g. FluctuzBot
    # Bot API token and the secret Telegram echoes in X-Telegram-Bot-Api-Secret-Token.
    # Empty secret = the Telegram webhook is off (404). One bot per environment (roadmap 3.0).
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    # The old secret, still accepted while a rotation is under way (roadmap 7.4, runbook
    # "Rotasi secret webhook"); empty when not rotating.
    telegram_webhook_secret_previous: str = ""
    # Linked from the consent sentence the bot sends when someone joins (UU PDP).
    privacy_policy_url: str = ""
    whatsapp_public_number: str = ""  # digits with country code, e.g. 6281100000000

    # Chat media (photos from extension workers). Off = files go to `media_dir` on local disk
    # (tests, quick local runs); on = an S3-compatible bucket (MinIO, R2, S3). Private bucket:
    # files are served through signed URLs only (security-model.md "Berkas").
    storage_enabled: bool = False
    storage_endpoint_url: str = ""
    storage_access_key: str = ""
    storage_secret_key: str = ""
    storage_bucket: str = ""
    storage_region: str = "us-east-1"
    storage_presign_expiry_seconds: int = 600
    # Every object key starts with this, so a shared bucket keeps Fluctuz files apart.
    storage_key_prefix: str = "fluctuz/"
    media_dir: str = "var/media"
    # Telegram bots cannot download files above 20 MB.
    media_max_bytes: int = 20 * 1024 * 1024
    # Photos scoring below this (edge variance, app/core/images.py) are blurry: the bot asks once
    # for a sharper one. 0 turns the check off.
    photo_blur_threshold: float = 20.0
    # A new report's photo whose fingerprint differs from an earlier report's photo in this many
    # bits or fewer is the same photo (reports/duplicates.py): the report goes to review.
    # Recompressing or resizing changes up to 3 of 64; different photos differ in 12 or more.
    # Negative turns the check off.
    photo_duplicate_distance: int = 5

    # Speech to text (roadmap 12, D7). "fake" reads the audio as the spoken text (development,
    # devtools, tests) and only runs for Voice Lab topics; "openai" transcribes every voice note
    # in a chat with an active topic, so a spoken answer counts like a typed one.
    stt_provider: Literal["fake", "openai"] = "fake"
    stt_model: str = "gpt-4o-mini-transcribe"
    # Empty = the OPENAI_* values below. Set both to send voice notes to another
    # OpenAI-compatible transcription endpoint (Groq Whisper, for example).
    stt_api_key: str = ""
    stt_base_url: str = ""

    # Language model (roadmap 12.7, D7) for reading chat answers the parsers cannot, and for
    # checking report photos. "off" keeps the bot fully deterministic; "openai" calls the OpenAI
    # API. An answer it reads is always confirmed by the extension worker before it is saved
    # (conversation-engine.md "Deterministik dulu"); a photo note is advice for reviewers only.
    llm_provider: Literal["off", "openai"] = "off"
    openai_api_key: str = ""
    # Empty = api.openai.com; set for Azure OpenAI or another OpenAI-compatible endpoint.
    openai_base_url: str = ""
    llm_model: str = "gpt-5.4-mini"
    # Model prices beyond OpenAI's in ai/prices.py, as JSON ({"<model>": {"input": …, "output":
    # …}} per 1M tokens, or {"per_minute": …}); for the AI call log's cost.
    ai_prices: str = ""
    # Per-job models, so each job can use the cheapest model that does it well. Empty = LLM_MODEL.
    # Both must accept images: the first reads receipts and slips (small print), the second
    # only judges a report photo (blurry, dark, off topic).
    llm_photo_model: str = ""
    llm_photo_check_model: str = ""
    # Sent only when set; reasoning models (gpt-5 family) accept it, others reject it.
    llm_reasoning_effort: str = "low"
    # The call runs inside the chat's transaction: keep it short; on timeout the bot falls back
    # to asking again, as it did before.
    llm_timeout_seconds: float = 15.0

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @property
    def telegram_camera_url(self) -> str:
        """The in-chat camera page (Telegram Mini App). Telegram only opens https pages, so it is
        empty (no camera button) while the web app is served over plain http."""
        base = self.app_base_url.rstrip("/")
        return f"{base}/tg/camera" if base.startswith("https://") else ""

    @cached_property
    def trusted_origins(self) -> frozenset[str]:
        extra = (o.strip().rstrip("/") for o in self.allowed_origins.split(","))
        return frozenset({self.app_base_url.rstrip("/"), *(o for o in extra if o)})


settings = Settings()  # pyright: ignore[reportCallIssue]  # values come from env
