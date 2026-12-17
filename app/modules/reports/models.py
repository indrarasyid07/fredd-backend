import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey, WorkspaceOwned


class Report(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """One field report (Laporan). `answers` keeps every answer as the chat stored it; the filter
    columns are copied from it once, at creation, so the dashboard never parses JSON."""

    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("workspace_id", "code"),
        CheckConstraint(
            "condition is null or condition in ('healthy', 'attention', 'infected')",
            name="condition",
        ),
        CheckConstraint(
            "review_status in ('auto_approved', 'needs_review', 're_requested', 'approved',"
            " 'rejected')",
            name="review_status",
        ),
        Index("ix_reports_workspace_received", "workspace_id", text("received_at desc")),
        Index(
            "ix_reports_workspace_region_received",
            "workspace_id",
            "region_id",
            text("received_at desc"),
        ),
        Index(
            "ix_reports_workspace_condition_received",
            "workspace_id",
            "condition",
            text("received_at desc"),
        ),
        Index(
            "ix_reports_workspace_plot_received",
            "workspace_id",
            "plot_key",
            text("received_at desc"),
        ),
        Index("ix_reports_worker_received", "extension_worker_id", text("received_at desc")),
        Index(
            "ix_reports_workspace_review_received",
            "workspace_id",
            "review_status",
            text("received_at desc"),
        ),
    )

    # LP-YYMM-NNNN, per workspace and month (B-XXX).
    code: Mapped[str] = mapped_column(String(20))
    form_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forms.id", ondelete="RESTRICT"))
    form_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("form_versions.id", ondelete="RESTRICT")
    )
    extension_worker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("extension_workers.id", ondelete="RESTRICT")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL")
    )
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    # Most specific platform region of the point (district, else regency).
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reference_data.id", ondelete="SET NULL")
    )
    # The subject the report is about (fitur umum Fase 2), from the structure's subject field.
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subjects.id", ondelete="SET NULL"), index=True
    )
    # No field role points at a commodity yet; stays null until one does.
    commodity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reference_data.id", ondelete="SET NULL")
    )
    condition: Mapped[str | None] = mapped_column(String(16))
    area_ha: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    # 50 m grid cell + worker + structure, for "unique plots" (dashboard.md).
    plot_key: Mapped[str | None] = mapped_column(String(64))
    complete: Mapped[bool] = mapped_column(Boolean)
    needs_review: Mapped[bool] = mapped_column(Boolean, server_default="false")
    review_reasons: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Voice Lab (roadmap 12.3): the sentence that filled the report: transcript, audio object
    # key, and per field the words heard and the confidence. Null for chat reports.
    voice: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # A supervisor checked the values (roadmap 12.5); verified reports are no longer corrected.
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Review queue (roadmap 5.3, B-XXX): `auto_approved` / `needs_review` at creation, then a
    # reviewer approves (also sets `verified_*`) or rejects. Rejected reports leave the dashboard.
    review_status: Mapped[str] = mapped_column(String(16), server_default="auto_approved")
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(500))


class ReportPhoto(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "report_photos"

    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    # Which field the file answered, and its place in that answer.
    field_key: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)
    # Storage key of the copy made from the chat ("telegram:<file_id>" while it could not be made).
    object_key: Mapped[str] = mapped_column(String(300))
    # The thumbnail beside it (roadmap 5.1); null for photos stored before.
    thumb_key: Mapped[str | None] = mapped_column(String(300))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    # Edge variance when it arrived (app/core/images.py); lower = blurrier.
    blur_score: Mapped[float | None] = mapped_column(Float)
    ai_note: Mapped[str | None] = mapped_column(String(500))
    # The image's fingerprint (app/core/images.py) as a signed 64-bit number; null for files,
    # flat images and photos stored before it.
    photo_hash: Mapped[int | None] = mapped_column(BigInteger)
    # The earlier report's photo this one matches (reports/duplicates.py); null when none.
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("report_photos.id", ondelete="SET NULL")
    )


class ReportCodeCounter(Base):
    """The last number handed out per workspace and month. Taken with one atomic upsert, so two
    reports at the same moment never share a code (never "largest + 1")."""

    __tablename__ = "report_code_counters"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    # YYMM in the workspace's time zone.
    period: Mapped[str] = mapped_column(String(4), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer)


class ReportValue(UUIDPrimaryKey, WorkspaceOwned, Base):
    """One choice or number answer of a report, copied at creation (D17) so dashboard widgets
    aggregate any field with plain SQL, never by parsing `answers`. A multiple choice answer is
    one row per chosen value. `received_at` repeats the report's, for range filters."""

    __tablename__ = "report_values"
    __table_args__ = (
        CheckConstraint("(choice is null) <> (number is null)", name="one_value"),
        Index(
            "ix_report_values_field_received",
            "workspace_id",
            "form_id",
            "field_key",
            text("received_at desc"),
        ),
    )

    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    form_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forms.id", ondelete="CASCADE"))
    field_key: Mapped[str] = mapped_column(String(64))
    choice: Mapped[str | None] = mapped_column(String(200))
    number: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReportCorrection(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """One value a supervisor changed, with the mandatory reason (roadmap 12.5). The report keeps
    the new value; this row keeps what it was, for the history and the audit trail."""

    __tablename__ = "report_corrections"

    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    field_key: Mapped[str] = mapped_column(String(64))
    old_value: Mapped[Any] = mapped_column(JSONB(none_as_null=True), nullable=True)
    new_value: Mapped[Any] = mapped_column(JSONB(none_as_null=True), nullable=True)
    reason: Mapped[str] = mapped_column(String(500))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ReportExport(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """One download job (roadmap 5.4): what was asked, how far it got, and the file it wrote.
    The file stays in private storage for 7 days, then the row is marked `expired`."""

    __tablename__ = "report_exports"
    __table_args__ = (
        CheckConstraint(
            "status in ('queued', 'running', 'done', 'failed', 'expired')", name="status"
        ),
        Index("ix_report_exports_workspace_status", "workspace_id", "status"),
    )

    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The request as sent (CreateExportRequest) plus the resolved `since`/`until`.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    object_key: Mapped[str | None] = mapped_column(String(300))
    filename: Mapped[str | None] = mapped_column(String(200))
    row_count: Mapped[int | None] = mapped_column(Integer)
    # Why it failed, in Indonesian, for the person who asked.
    error: Mapped[str | None] = mapped_column(String(300))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportExportSchedule(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """A download made on its own every day or week and announced to members by email (B-XXX).
    Each run is an ordinary `report_exports` row; its recipients may download it."""

    __tablename__ = "report_export_schedules"
    __table_args__ = (
        CheckConstraint("frequency in ('daily', 'weekly')", name="frequency"),
        CheckConstraint("format in ('xlsx', 'csv')", name="format"),
        CheckConstraint("hour between 0 and 23", name="hour"),
        CheckConstraint("weekday is null or weekday between 0 and 6", name="weekday"),
        Index("ix_report_export_schedules_due", "next_run_at", postgresql_where=text("active")),
    )

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    form_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("forms.id", ondelete="CASCADE"))
    format: Mapped[str] = mapped_column(String(8))
    frequency: Mapped[str] = mapped_column(String(8))
    # Monday = 0; weekly only.
    weekday: Mapped[int | None] = mapped_column(Integer)
    # Local hour (workspace time zone) the file is made.
    hour: Mapped[int] = mapped_column(Integer)
    # The rest of an export request: columns, include, anonymize_farmers.
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    recipient_user_ids: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_export_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("report_exports.id", ondelete="SET NULL")
    )


class ReportApproval(UUIDPrimaryKey, WorkspaceOwned, Base):
    """One signature of a report's approval chain (fitur umum Fase 5): step, signer, comment."""

    __tablename__ = "report_approvals"
    __table_args__ = (UniqueConstraint("report_id", "step_index"),)

    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    step_index: Mapped[int] = mapped_column(Integer)
    step_name: Mapped[str] = mapped_column(String(40))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(Text)
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReportAssignment(UUIDPrimaryKey, Timestamps, WorkspaceOwned, Base):
    """The follow-up officer of a report (roadmap 5.6, D15: a member of the workspace). One row per
    report: reassigning changes it; the history is in the audit log."""

    __tablename__ = "report_assignments"
    __table_args__ = (
        UniqueConstraint("report_id"),
        CheckConstraint("status in ('assigned', 'resolved')", name="status"),
        Index("ix_report_assignments_assignee", "workspace_id", "assignee_user_id", "status"),
    )

    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"))
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="assigned")
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders: Mapped[int] = mapped_column(Integer, server_default="0")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
