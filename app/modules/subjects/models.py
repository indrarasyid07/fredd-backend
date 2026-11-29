from typing import Any

from sqlalchemy import CheckConstraint, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey, WorkspaceOwned

SUBJECT_STATUSES = ("active", "archived")


class Subject(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """One subject of a workspace. `kind` comes from the structure's subject field
    (`subject_kind`, e.g. "pasien", "batch"); `code` is what people type or say and is unique per
    kind, ignoring case; `attributes` holds whatever the workspace records about it."""

    __tablename__ = "subjects"
    __table_args__ = (
        CheckConstraint(
            "status in (" + ", ".join(f"'{s}'" for s in SUBJECT_STATUSES) + ")", name="status"
        ),
        Index("subjects_code_uq", "workspace_id", "kind", func.lower(text("code")), unique=True),
        Index("subjects_kind_idx", "workspace_id", "kind", "updated_at"),
    )

    kind: Mapped[str] = mapped_column(String(40))
    code: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
