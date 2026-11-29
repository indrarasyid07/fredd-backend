import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", min_length=1, max_length=40)]
SubjectStatus = Literal["active", "archived"]


class SubjectRef(BaseModel):
    """A subject as a report shows it."""

    id: uuid.UUID
    kind: str
    code: str
    name: str


class SubjectOut(SubjectRef):
    status: SubjectStatus
    attributes: dict[str, Any]
    report_count: int
    last_report_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SubjectKindOut(BaseModel):
    kind: str
    label: str
    """The kind as people read it ("pasien" → "Pasien")."""
    count: int


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# Attribute values are short text, numbers or yes/no, by key.
AttributeValue = Annotated[str, Field(max_length=200)] | float | bool | None


class CreateSubjectRequest(_In):
    kind: Kind
    code: str = Field(min_length=1, max_length=60)
    name: str | None = Field(default=None, max_length=120)
    attributes: dict[Annotated[str, Field(max_length=40)], AttributeValue] = Field(
        default_factory=dict, max_length=30
    )


class UpdateSubjectRequest(_In):
    code: str | None = Field(default=None, min_length=1, max_length=60)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    status: SubjectStatus | None = None
    attributes: dict[Annotated[str, Field(max_length=40)], AttributeValue] | None = Field(
        default=None, max_length=30
    )
