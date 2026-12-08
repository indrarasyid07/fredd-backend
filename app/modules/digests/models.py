import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey, WorkspaceOwned


class DigestSubscription(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """A member who wants the daily summary email of this workspace (B-XXX)."""

    __tablename__ = "digest_subscriptions"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The local day the last summary covered: one email per day, even if the cron runs twice.
    last_sent_for: Mapped[date | None] = mapped_column(Date)
