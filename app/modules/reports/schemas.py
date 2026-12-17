import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.findings.schemas import FindingBrief
from app.modules.subjects.schemas import SubjectRef

Condition = Literal["healthy", "attention", "infected"]
# "unknown" = reports without a condition (structure without a `condition` field, or skipped).
ConditionFilter = Literal["healthy", "attention", "infected", "unknown"]
Channel = Literal["telegram", "whatsapp"]
# Review queue (roadmap 5.3): set at creation, then changed by a reviewer.
ReviewStatus = Literal["auto_approved", "needs_review", "re_requested", "approved", "rejected"]


class NamedRef(BaseModel):
    id: uuid.UUID
    name: str


class ReportListItemOut(BaseModel):
    """One row of a report list (dashboard "Laporan terbaru", activity feed, tables)."""

    id: uuid.UUID
    code: str
    form: NamedRef
    worker: NamedRef
    channel: Channel
    region: NamedRef | None
    condition: Condition | None
    area_ha: float | None
    photo_count: int
    needs_review: bool
    review_status: ReviewStatus
    # The first reason the report waits for review, in Indonesian; null when none.
    review_reason: str | None = None
    complete: bool
    received_at: datetime
    # Voice Lab: what was said, for reports filled from a voice note; null otherwise.
    transcript: str | None = None
    # What the report is about (structure's subject field); null when it has none.
    subject: SubjectRef | None = None
    # A supervisor verified the values (roadmap 12.5).
    verified: bool = False


class ReportFieldOut(BaseModel):
    """One answer, labelled by the structure version the report was made with."""

    key: str
    label: str
    type: str
    # The stored answer (decimal string, ISO date, option value, list, {lat, lng}...); null
    # when skipped.
    value: Any
    # How it reads in Indonesian ("1,5 ha", "Padi", "Dilewati").
    display: str
    unit: str | None = None
    out_of_spec: bool = False
    """A number outside its specification limits (kept, sent to review)."""
    spec: str | None = None
    """The limits that applied, as they read ("6,5–8,5", "minimal 2"); null without limits."""
    computed: bool = False
    """Worked out from other answers (`formula`); not corrected directly."""
    human_only: bool = False
    """Filled by a person on the dashboard; the report cannot be verified while it is empty."""


class DuplicateOfOut(BaseModel):
    report_id: uuid.UUID
    code: str


class ReportPhotoOut(BaseModel):
    id: uuid.UUID
    field_key: str
    position: int
    # Signed link, valid until `expires_at`; null while the file is not in Fluctuz storage.
    url: str | None
    # A small copy (longest side 192 px) for galleries, same expiry; null for photos stored
    # before roadmap 5.1: show `url` instead.
    thumb_url: str | None = None
    expires_at: datetime | None
    # Scored blurry when it arrived; the bot asked once for a sharper one and kept this one.
    blurry: bool = False
    # A vision model's note for reviewers (roadmap 12.7): what the photo shows, and a
    # "Perlu dicek (…)" prefix when it is blurry, dark, off topic or contradicts the answers.
    # Advice only; null until checked, or when the check is off or failed.
    ai_note: str | None = None
    # The earlier report of the organization holding the same photo (reports/duplicates.py);
    # null when none, or when that report was deleted.
    duplicate_of: DuplicateOfOut | None = None


class ReportLocationOut(BaseModel):
    lat: float
    lng: float
    accuracy_m: float | None


class ReportReviewOut(BaseModel):
    needs_review: bool
    status: ReviewStatus
    # Why, in Indonesian ("Luas lahan di atas 50 ha").
    reasons: list[str]
    rejected_at: datetime | None = None
    # Name of the reviewer who rejected it; null if not rejected or the account is gone.
    rejected_by: str | None = None
    rejection_reason: str | None = None


class RejectReportRequest(BaseModel):
    # Shown in the report's history ("Foto bukan lahan yang dilaporkan").
    reason: str = Field(min_length=3, max_length=500)


class ApprovePassingRequest(BaseModel):
    """Approve every report that passed the automatic checks, in this window."""

    form_id: uuid.UUID | None = None
    extension_worker_id: uuid.UUID | None = None
    since: datetime | None = None
    until: datetime | None = None


class ApprovePassingOut(BaseModel):
    approved: int


class ReviewSummaryOut(BaseModel):
    """Counts per review status for the queue's tabs and KPIs (roadmap 5.3)."""

    total: int
    auto_approved: int
    needs_review: int
    re_requested: int
    approved: int
    rejected: int


class VoiceFieldOut(BaseModel):
    key: str
    label: str
    # The words this value was read from, and how sure Fluctuz was (0–1).
    heard: str
    confidence: float
    confident: bool


class ReportVoiceOut(BaseModel):
    """The voice note that filled the report (Voice Lab, roadmap 12.3/12.4)."""

    transcript: str
    # Signed link to the recording, valid until `audio_expires_at`; null when not served.
    audio_url: str | None
    audio_expires_at: datetime | None
    fields: list[VoiceFieldOut]


class ApprovalSignerOut(BaseModel):
    id: uuid.UUID
    name: str


class ApprovalStepOut(BaseModel):
    index: int
    name: str
    signers: list[ApprovalSignerOut]
    """Members who may sign this step."""
    signed_by: ApprovalSignerOut | None = None
    signed_at: datetime | None = None
    comment: str | None = None


class ReportApprovalOut(BaseModel):
    """The structure's approval chain for this report (fitur umum Fase 5)."""

    steps: list[ApprovalStepOut]
    current: int | None
    """Index of the next step to sign; null when every step is signed."""


class SignReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=128)
    """The signer's own password, asked again for this signature."""
    comment: str | None = Field(default=None, max_length=500)


class ReportVerificationOut(BaseModel):
    verified: bool
    verified_at: datetime | None
    # Name of the supervisor; null if not verified or the account is gone.
    verified_by: str | None


class ReportCorrectionOut(BaseModel):
    field_key: str
    label: str
    old_display: str
    new_display: str
    reason: str
    by: str | None
    at: datetime


class CorrectValueRequest(BaseModel):
    field_key: str = Field(min_length=1, max_length=64)
    # The right value as the supervisor types it ("26 derajat", "Lolos", "S-2042").
    value: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=3, max_length=500)


class ReportFormOut(NamedRef):
    version: int


class ReportDetailOut(BaseModel):
    id: uuid.UUID
    code: str
    form: ReportFormOut
    worker: NamedRef
    channel: Channel
    received_at: datetime
    location: ReportLocationOut | None
    region: NamedRef | None
    condition: Condition | None
    area_ha: float | None
    complete: bool
    subject: SubjectRef | None = None
    findings: list[FindingBrief] = []
    approval: ReportApprovalOut | None = None
    """Null when the structure has no approval chain (single "Verifikasi")."""
    """Follow-ups opened from this report (values outside limits, raised by staff)."""
    fields: list[ReportFieldOut]
    photos: list[ReportPhotoOut]
    review: ReportReviewOut
    voice: ReportVoiceOut | None = None
    verification: ReportVerificationOut
    corrections: list[ReportCorrectionOut]


class VoiceSummaryOut(BaseModel):
    """Counts behind the Voice page and an analyst's profile (roadmap 12.4). Days and months
    follow the workspace time zone; the client only formats these numbers (B-044)."""

    # Every voice report, and how many still wait for a supervisor.
    total: int
    pending: int
    verified: int
    today: int
    yesterday: int
    today_telegram: int
    today_whatsapp: int
    this_month: int
    last_month: int
    # Mean confidence (0–1) of every value read from speech in the last 7 days; null if none.
    confidence_7d: float | None
    # Last 30 days: share (0–1) of voice reports with at least one correction; null if none.
    corrected_share_30d: float | None
    # Label of the field corrected most often in the last 30 days; null if none.
    most_corrected: str | None


# --- Report downloads (roadmap 5.4) -------------------------------------------------------------

ExportSpan = Literal["today", "7d", "30d", "custom"]
ReportExportFormat = Literal["pdf", "xlsx", "csv"]
ReportExportStatus = Literal["queued", "running", "done", "failed", "expired"]


class ExportRange(BaseModel):
    """`today`, the last 7 or 30 days including today, or `custom` from/to (local dates in the
    workspace time zone, both inclusive, at most 366 days)."""

    model_config = {"populate_by_name": True}

    type: ExportSpan
    from_: date | None = Field(default=None, alias="from")
    to: date | None = None


class ExportInclude(BaseModel):
    # Map: PDF only. Photos: Excel adds a photo count column; CSV refuses both.
    map: bool = False
    photos: bool = False
    # Coordinates, GPS accuracy and location answers.
    gps: bool = True


class ExportColumn(BaseModel):
    """One column of a mapped export: a fixed report value or one field's answer (`field:<key>`),
    under the header the client's own format uses."""

    source: str = Field(min_length=1, max_length=80)
    """`code`, `worker`, `received_at`, `region`, `complete`, `needs_review`, `latitude`,
    `longitude`, `accuracy_m`, `photo_count`, or `field:<key>` for a field of the structure."""
    header: str = Field(min_length=1, max_length=100)


class ExportColumnOptionOut(BaseModel):
    source: str
    label: str
    """The default header: Fluctuz's own column title."""


class CreateExportRequest(BaseModel):
    format: ReportExportFormat
    range: ExportRange
    # Required for CSV (one structure, one set of columns); Excel writes one sheet per structure.
    form_id: uuid.UUID | None = None
    region_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    conditions: list[ConditionFilter] = Field(default_factory=list, max_length=4)
    include: ExportInclude = Field(default_factory=ExportInclude)
    # Fields with role "person" (a farmer's name) are written as initials.
    anonymize_farmers: bool = False
    # The client's column layout: only these columns, in this order, under these headers. Needs
    # one structure (form_id). Empty = Fluctuz's own layout.
    columns: list[ExportColumn] = Field(default_factory=list, max_length=200)


class ReportExportOut(BaseModel):
    id: uuid.UUID
    status: ReportExportStatus
    format: ReportExportFormat
    row_count: int | None
    filename: str | None
    # Why it failed, in Indonesian; null otherwise.
    error: str | None
    created_at: datetime
    finished_at: datetime | None
    # The file is deleted then (7 days after it was written).
    expires_at: datetime | None


class ReportCountOut(BaseModel):
    count: int


# --- Follow-up officer (roadmap 5.6, D15) --------------------------------------------------------


class AssigneeOut(BaseModel):
    """A member who can be the follow-up officer (no email: reviewers see this list too)."""

    user_id: uuid.UUID
    name: str
    role: str


class AssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignee_user_id: uuid.UUID
    note: str | None = Field(default=None, max_length=500)


class AssignmentOut(BaseModel):
    status: Literal["assigned", "resolved"]
    assignee: AssigneeOut | None  # null when the officer left the workspace
    note: str | None
    assigned_by: str | None
    assigned_at: datetime
    reminded_at: datetime | None
    reminders: int
    resolved_at: datetime | None
    resolved_by: str | None


# --- Scheduled downloads (B-XXX) ------------------------------------------------------------------


class CreateExportScheduleRequest(BaseModel):
    form_id: uuid.UUID
    format: Literal["xlsx", "csv"] = "xlsx"
    frequency: Literal["daily", "weekly"]
    weekday: int | None = Field(default=None, ge=0, le=6)
    """Monday = 0; required for weekly."""
    hour: int = Field(default=7, ge=0, le=23)
    """Local hour (workspace time zone)."""
    columns: list[ExportColumn] = Field(default_factory=list, max_length=200)
    anonymize_farmers: bool = False
    recipient_user_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    """Approved members of the workspace."""


class UpdateExportScheduleRequest(BaseModel):
    active: bool | None = None


class ExportScheduleOut(BaseModel):
    id: uuid.UUID
    form_id: uuid.UUID
    form_name: str
    format: Literal["xlsx", "csv"]
    frequency: Literal["daily", "weekly"]
    weekday: int | None
    hour: int
    columns: list[ExportColumn]
    anonymize_farmers: bool
    recipient_user_ids: list[uuid.UUID]
    active: bool
    next_run_at: datetime
    last_run_at: datetime | None
    last_export_id: uuid.UUID | None
