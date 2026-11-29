import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey, WorkspaceOwned

FINDING_SOURCES = ("out_of_spec", "manual", "missed_check")
FINDING_SEVERITIES = ("minor", "major", "critical")
FINDING_STATUSES = ("open", "in_progress", "resolved", "cancelled")
OPEN_STATUSES = ("open", "in_progress")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in (" + ", ".join(f"'{v}'" for v in values) + ")"


class Finding(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """One finding. `actions` = [{text, done}], the corrective and preventive steps (CAPA)."""

    __tablename__ = "findings"
    __table_args__ = (
        UniqueConstraint("workspace_id", "code"),
        CheckConstraint(_in("source", FINDING_SOURCES), name="source"),
        CheckConstraint(_in("severity", FINDING_SEVERITIES), name="severity"),
        CheckConstraint(_in("status", FINDING_STATUSES), name="status"),
        Index("findings_status_idx", "workspace_id", "status", "created_at"),
    )

    code: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(16))
    report_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reports.id", ondelete="SET NULL"), index=True
    )
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subjects.id", ondelete="SET NULL"), index=True
    )
    # The structure and, for a missed check, the worker it is about (Fase 4).
    form_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("forms.id", ondelete="SET NULL"))
    extension_worker_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("extension_workers.id", ondelete="SET NULL")
    )
    field_key: Mapped[str | None] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(10), server_default="major")
    # Free classification, e.g. a GMP deviation class or a disease group.
    category: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16), server_default="open")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    due_date: Mapped[date | None] = mapped_column(Date)
    actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    resolution: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Null when Fluctuz opened it (a value outside its limits, a missed check).
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class FindingCodeCounter(Base):
    """The last number handed out per workspace and month (TM-YYMM-NNNN), taken atomically."""

    __tablename__ = "finding_code_counters"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    period: Mapped[str] = mapped_column(String(4), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer)
