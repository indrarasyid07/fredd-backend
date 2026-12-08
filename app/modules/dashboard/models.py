import uuid
from typing import Any

from sqlalchemy import ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey, WorkspaceOwned


class DashboardLayout(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """Widgets an admin or form editor arranged for one structure's dashboard (roadmap 11.3b,
    D17). Without a row the sector's default layout applies."""

    __tablename__ = "dashboard_layouts"
    __table_args__ = (UniqueConstraint("workspace_id", "form_id"),)

    form_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forms.id", ondelete="CASCADE"))
    # A flat list of WidgetIn, in order; the dashboard puts tiles side by side, three a row.
    widgets: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class DashboardSetting(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """Which dashboard a workspace opens on: one structure, or every structure when null."""

    __tablename__ = "dashboard_settings"
    __table_args__ = (UniqueConstraint("workspace_id"),)

    default_form_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forms.id", ondelete="SET NULL")
    )
