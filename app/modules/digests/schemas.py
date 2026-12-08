from pydantic import BaseModel


class DigestOut(BaseModel):
    subscribed: bool
    hour: int
    """Local hour the summary is sent."""


class UpdateDigestRequest(BaseModel):
    subscribed: bool


class DigestNumbers(BaseModel):
    reports: int
    infected: int
    to_review: int
    """Reports still waiting for a reviewer (any day)."""
    findings_opened: int
    findings_open: int
    missed_checks_open: int
