import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FindingSource = Literal["out_of_spec", "manual", "missed_check"]
Severity = Literal["minor", "major", "critical"]
FindingStatus = Literal["open", "in_progress", "resolved", "cancelled"]


class FindingAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=300)
    done: bool = False


class RefOut(BaseModel):
    id: uuid.UUID
    label: str


class FindingBrief(BaseModel):
    """A finding as a report or a subject lists it."""

    id: uuid.UUID
    code: str
    title: str
    severity: Severity
    status: FindingStatus


class FindingOut(FindingBrief):
    source: FindingSource
    field_key: str | None
    detail: str | None
    category: str | None
    report: RefOut | None
    """The report it came from: label = report code."""
    subject: RefOut | None
    """The subject it is about: label = subject name."""
    owner: RefOut | None
    """Who follows it up: label = name."""
    due_date: date | None
    overdue: bool
    """Still open past its due date (workspace time zone)."""
    actions: list[FindingAction]
    resolution: str | None
    resolved_at: datetime | None
    resolved_by: RefOut | None
    created_by: RefOut | None
    """Null when Fluctuz opened it."""
    created_at: datetime
    updated_at: datetime


class FindingSummaryOut(BaseModel):
    open: int
    overdue: int
    mine: int
    """Open findings the signed-in member follows up."""


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateFindingRequest(_In):
    title: str = Field(min_length=3, max_length=200)
    detail: str | None = Field(default=None, max_length=4000)
    severity: Severity = "major"
    category: str | None = Field(default=None, max_length=60)
    report_id: uuid.UUID | None = None
    subject_id: uuid.UUID | None = None
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None
    actions: list[FindingAction] = Field(default_factory=list, max_length=30)


class UpdateFindingRequest(_In):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    detail: str | None = Field(default=None, max_length=4000)
    severity: Severity | None = None
    category: str | None = Field(default=None, max_length=60)
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None
    status: FindingStatus | None = None
    resolution: str | None = Field(default=None, max_length=4000)
    actions: list[FindingAction] | None = Field(default=None, max_length=30)
