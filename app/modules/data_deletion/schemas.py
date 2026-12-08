import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DeletionStatus = Literal["scheduled", "cancelled", "done"]


class DeletionCountsOut(BaseModel):
    reports: int = 0
    photos: int = 0
    messages: int = 0
    findings: int = 0
    exports: int = 0


class DataDeletionOut(BaseModel):
    id: uuid.UUID
    status: DeletionStatus
    requested_at: datetime
    run_at: datetime
    """Deletion runs then, unless cancelled first."""
    cancelled_at: datetime | None
    completed_at: datetime | None
    counts: DeletionCountsOut


class DataDeletionStateOut(BaseModel):
    current: DataDeletionOut | None
    """The scheduled request, else the latest one; null when none was ever made."""
    preview: DeletionCountsOut
    """What would go if it ran now."""
    grace_days: int


class RequestDeletionRequest(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=200)
    """The workspace's name, typed by the admin."""
