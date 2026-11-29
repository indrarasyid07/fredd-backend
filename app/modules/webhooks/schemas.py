import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

WebhookEvent = Literal["report.verified", "finding.opened"]


class WebhookOut(BaseModel):
    id: uuid.UUID
    url: str
    events: list[WebhookEvent]
    active: bool
    last_status: int | None
    last_error: str | None
    last_attempt_at: datetime | None
    created_at: datetime


class WebhookCreatedOut(WebhookOut):
    secret: str
    """Shown only now: verify `X-Fluctuz-Signature` with it."""


class DeliveryOut(BaseModel):
    id: uuid.UUID
    event: str
    status: Literal["pending", "sent", "failed"]
    attempts: int
    last_status: int | None
    last_error: str | None
    created_at: datetime
    delivered_at: datetime | None


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateWebhookRequest(_In):
    url: str = Field(min_length=10, max_length=500)
    events: list[WebhookEvent] = Field(min_length=1, max_length=2)


class UpdateWebhookRequest(_In):
    url: str | None = Field(default=None, min_length=10, max_length=500)
    events: list[WebhookEvent] | None = Field(default=None, min_length=1, max_length=2)
    active: bool | None = None
