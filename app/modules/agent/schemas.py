"""Pengaturan agent: how an organization's agent speaks and what it may do on its own."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.conversations.engine.types import AgentStyle

MAX_TEST_MESSAGES = 40


class AgentSettings(BaseModel):
    """What an admin edits. Stored in `workspaces.settings["agent"]`."""

    model_config = ConfigDict(extra="forbid")

    # Shown when the agent introduces itself ("Saya Fluctuz, ...").
    name: str = Field(default="Fluctuz", min_length=1, max_length=40)
    # friendly (Ramah) or brief (Singkat): how much the agent says around each question.
    style: AgentStyle = "friendly"
    # Sent once a worker has joined; null = the default greeting for the style.
    greeting: str | None = Field(default=None, max_length=200)
    # Voice notes are transcribed and report photos get an AI note (roadmap 12.7).
    voice_and_photos: bool = True
    # Answers the rules cannot read are read by a language model, then confirmed.
    read_free_answers: bool = True
    # "Jawab sekaligus": one message may answer several fields, confirmed with one tap
    # (multi-answer-chat.md). Off by default while it is piloted.
    multi_answers: bool = False

    @field_validator("style", mode="before")
    @classmethod
    def _style(cls, value: object) -> object:
        # The formal style was removed (agent-persona.md); organizations that saved it keep
        # their name and greeting and speak in the default style.
        return "friendly" if value == "formal" else value

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Nama agent wajib diisi.")
        return value

    @field_validator("greeting")
    @classmethod
    def _greeting(cls, value: str | None) -> str | None:
        value = " ".join(value.split()) if value else None
        return value or None


class AgentSettingsOut(AgentSettings):
    # When an admin last saved them; null while the organization uses the defaults.
    updated_at: datetime | None = None
    # Whether the platform can do the AI parts at all (an OpenAI key on the server). When false
    # the two AI switches are stored but have no effect.
    ai_available: bool = False
    voice_available: bool = False


class AgentPreviewOut(BaseModel):
    """The lines the settings change, for the preview next to the form."""

    after_join: str
    report_start: str
    # The report's opening line alone, without the first question (the wizard adds its own).
    report_opening: str
    report_saved: str


# --- Test chat ----------------------------------------------------------------------------------


class TestLocation(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class ChatInput(BaseModel):
    """One message of the admin's test chat: typed text, a tapped button's value, a shared
    location, a photo (no file: the test only needs to know one was sent) or a voice note (`text`
    is what was said)."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(default=None, max_length=500)
    button: str | None = Field(default=None, max_length=100)
    location: TestLocation | None = None
    photo: bool | None = None
    voice: bool | None = None
    # The language model's reading returned for this message earlier; replays reuse it instead
    # of asking again.
    ai_text: str | None = Field(default=None, max_length=200)
    # The same for a message read for several answers at once ("Jawab sekaligus"): field key →
    # value; {} when the model read it and found none.
    ai_values: dict[str, Annotated[str, Field(max_length=200)]] | None = Field(
        default=None, max_length=50
    )


class AgentTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    form_id: uuid.UUID
    # The settings to try (usually unsaved edits).
    settings: AgentSettings
    # The whole test chat so far, oldest first; the server replays it every time.
    messages: list[ChatInput] = Field(default_factory=list, max_length=MAX_TEST_MESSAGES)


class ChatButtonOut(BaseModel):
    label: str
    value: str


class ChatReplyOut(BaseModel):
    text: str
    buttons: list[ChatButtonOut]


class ChatTurnOut(BaseModel):
    # Index into `messages`; null for the greeting before the first message.
    message: int | None
    replies: list[ChatReplyOut]
    # What happened besides the replies, for the admin ("Jawaban dibaca AI sebagai 0,5").
    events: list[str]
    # The language model's reading of this message, to send back as `ai_text` next time.
    ai_text: str | None = None
    # Its reading for several answers at once, to send back as `ai_values` next time.
    ai_values: dict[str, str] | None = None


class AgentTestOut(BaseModel):
    form_name: str
    turns: list[ChatTurnOut]
    status: Literal["idle", "asking", "confirming_summary", "submitted", "needs_help", "other"]


class FormTestIn(BaseModel):
    """The wizard's Uji step (roadmap 3.12): the whole test chat so far, replayed on the draft."""

    model_config = ConfigDict(extra="forbid")

    messages: list[ChatInput] = Field(default_factory=list, max_length=MAX_TEST_MESSAGES)


class TestAnswerOut(BaseModel):
    key: str
    label: str
    value: str  # as shown to the admin ("2,5 ha", "2 foto", "-6.81, 107.14")


class FormTestOut(AgentTestOut):
    answers: list[TestAnswerOut]
