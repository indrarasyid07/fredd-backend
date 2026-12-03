import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.modules.reference_data.constants import (
    MAX_ALIASES,
    MAX_IMPORT_BYTES,
    EditableType,
    ReferenceType,
    RegionLevel,
)


class LatLng(BaseModel):
    lat: float
    lng: float


class ReferenceItemOut(BaseModel):
    id: uuid.UUID
    type: ReferenceType
    code: str | None
    value: str
    aliases: list[str]
    parent_id: uuid.UUID | None
    # Regions only.
    level: RegionLevel | None
    centroid: LatLng | None
    # GeoJSON MultiPolygon ([lng, lat] pairs), only when asked with `geometry=true`.
    geometry: dict[str, Any] | None = None
    # "platform" rows are shared by every workspace; "workspace" rows belong to this one.
    source: Literal["platform", "workspace"]


class RegionRef(BaseModel):
    id: uuid.UUID
    code: str | None
    value: str


class RegionPathOut(BaseModel):
    """Where a GPS point falls. Fields are null when the point is outside every boundary."""

    district: RegionRef | None
    regency: RegionRef | None
    province: RegionRef | None


def _clean_aliases(value: object) -> object:
    if not isinstance(value, list):
        return value
    seen: list[str] = []
    for item in value:
        word = str(item).strip().lower()
        if word and word not in seen:
            seen.append(word)
    return seen


class ReferenceItemIn(BaseModel):
    """A workspace's own commodity, farmer group or unit (roadmap 2.9)."""

    type: EditableType
    value: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=40)
    aliases: list[str] = Field(default_factory=list, max_length=MAX_ALIASES)

    _aliases = field_validator("aliases", mode="before")(_clean_aliases)

    @field_validator("value", "code")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() or None if v is not None else None


class ReferenceItemUpdate(BaseModel):
    """Only the fields present change; `code: null` clears it."""

    value: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=40)
    aliases: list[str] | None = Field(default=None, max_length=MAX_ALIASES)

    _aliases = field_validator("aliases", mode="before")(_clean_aliases)

    @field_validator("value", "code")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() or None if v is not None else None


class ReferenceImportIn(BaseModel):
    """CSV text with a header row: `nama` (or `value`), optional `kode`/`code` and
    `alias`/`aliases` (several separated by `;`)."""

    type: EditableType
    csv: str = Field(min_length=1, max_length=MAX_IMPORT_BYTES)


class ReferenceImportOut(BaseModel):
    created: int
    updated: int


class ReferenceCountOut(BaseModel):
    type: ReferenceType
    platform: int
    workspace: int


class ReferenceSummaryOut(BaseModel):
    counts: list[ReferenceCountOut]
