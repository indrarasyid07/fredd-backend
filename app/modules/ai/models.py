import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKey, WorkspaceOwned

AI_JOBS = (
    "answer",  # one answer the parsers could not read
    "sentence",  # one message (typed or a voice note) read for several fields
    "photo_read",  # a receipt, slip or display read for answers ("Baca struk dan foto")
    "explain",  # a worker's question about the question, answered
    "reply_check",  # a free-text reply judged: an answer, a question, or chatter
    "speech",  # a voice note transcribed
    "photo_check",  # a report photo noted for reviewers
)
AI_CALL_ORIGINS = ("chat", "test", "job")
AI_CALL_STATUSES = ("ok", "refused", "invalid", "failed")
AI_OUTCOMES = ("kept", "changed", "rejected", "dropped")


class AiCall(UUIDPrimaryKey, WorkspaceOwned, Base):
    """One call to a language or speech model (ai/calls.py). What the call cost and how long it
    took, and, for a value the worker was asked to confirm, what they did with it. Never what was
    said or answered: field keys only."""

    __tablename__ = "ai_calls"
    __table_args__ = (
        CheckConstraint("job in (" + ", ".join(f"'{j}'" for j in AI_JOBS) + ")", name="job"),
        CheckConstraint(
            "origin in (" + ", ".join(f"'{o}'" for o in AI_CALL_ORIGINS) + ")", name="origin"
        ),
        CheckConstraint(
            "status in (" + ", ".join(f"'{s}'" for s in AI_CALL_STATUSES) + ")", name="status"
        ),
        Index("ai_calls_usage_idx", "workspace_id", "occurred_at"),
        Index("ai_calls_conversation_idx", "conversation_id"),
    )

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL")
    )
    report_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reports.id", ondelete="SET NULL")
    )
    # chat: a worker's message; test: the test chat in Pengaturan agent; job: background work.
    origin: Mapped[str] = mapped_column(String(8))
    job: Mapped[str] = mapped_column(String(16))
    # Where the call went ("api.openai.com", "api.groq.com") and to which model.
    endpoint: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(100))
    # The first 12 hex digits of the instructions' SHA-256: which wording of a prompt was used.
    prompt_version: Mapped[str] = mapped_column(String(12))
    # ok: a usable reply; refused: the model declined or stopped early; invalid: a reply that
    # was not the JSON asked for; failed: no reply (network, timeout, an error status).
    status: Mapped[str] = mapped_column(String(8))
    error: Mapped[str | None] = mapped_column(String(200))
    latency_ms: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    # Speech: the audio's share of the input tokens, or its length when billed by the minute.
    audio_tokens: Mapped[int | None] = mapped_column(Integer)
    audio_seconds: Mapped[float | None] = mapped_column(Float)
    # From ai/prices.py at the time of the call; null for a model without a price there.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # The fields the call was asked about, and what the worker did with each value it gave
    # ({key: kept | changed | rejected | dropped}); a key is missing until they decide.
    fields: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    outcomes: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
