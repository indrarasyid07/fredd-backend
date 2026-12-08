import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey, WorkspaceOwned

DELETION_STATUSES = ("scheduled", "cancelled", "done")


class DataDeletionRequest(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """An organization asked for its field data to be deleted (B-XXX). It runs at `run_at`
    unless cancelled first; `counts` says what went."""

    __tablename__ = "data_deletion_requests"
    __table_args__ = (
        CheckConstraint(
            "status in (" + ", ".join(f"'{s}'" for s in DELETION_STATUSES) + ")", name="status"
        ),
        # At most one scheduled request per workspace.
        Index(
            "data_deletion_requests_one_scheduled",
            "workspace_id",
            unique=True,
            postgresql_where=text("status = 'scheduled'"),
        ),
    )

    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), server_default="scheduled")
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
