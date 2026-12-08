import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

DashboardRange = Literal["today", "7d", "30d"]


class ReportsTodayOut(BaseModel):
    value: int
    yesterday_same_time: int
    # (today − yesterday until the same hour) ÷ yesterday × 100, one decimal; null when 0.
    delta_pct: float | None
    # Reports per day for the last 7 days, oldest first, today last.
    trend: list[int]


class WorkersKpiOut(BaseModel):
    active: int  # active workers with a report today
    total: int  # active workers
    not_reported: int


class MonitoredLandOut(BaseModel):
    area_ha: float
    points: int
    regencies: int


class CompletionOut(BaseModel):
    # Today's reports with every required field ÷ today's reports × 100; null without reports.
    percent: int | None
    # Photos the bot asked again for as blurry today (roadmap 5.1).
    blurry_rejected: int


class KpisOut(BaseModel):
    reports_today: ReportsTodayOut
    workers: WorkersKpiOut
    monitored_land: MonitoredLandOut
    completion: CompletionOut


class DayCountOut(BaseModel):
    date: date
    count: int


class ConditionCountOut(BaseModel):
    key: Literal["healthy", "attention", "infected"]
    count: int
    # Rounded by largest remainder so the three add up to 100 (0 each without reports).
    percent: int


class RegionCountOut(BaseModel):
    region_id: uuid.UUID
    name: str
    count: int


class ConditionsOut(BaseModel):
    range: DashboardRange
    total: int  # reports with a known condition
    items: list[ConditionCountOut]
    unknown: int  # reports without a condition
    top_infected_regions: list[RegionCountOut]


class ChannelShareOut(BaseModel):
    """Share of the 7-day reports by channel, in percent (adds up to 100, or 0 and 0)."""

    whatsapp: int
    telegram: int


class HourlyOut(BaseModel):
    """Reports per local hour (24 entries, 0 = midnight) for yesterday and today so far."""

    yesterday: list[int]
    today: list[int]


class SetupOut(BaseModel):
    """Persiapan awal checklist on the empty dashboard (roadmap 4.5); each step is its own flag."""

    form_created: bool  # a structure exists
    test_run_done: bool  # a chat test finished (audit `form.test_run`, written by 3.12)
    channel_and_worker: bool  # at least one extension worker has joined
    has_reports: bool


class DashboardSummaryOut(BaseModel):
    as_of: datetime
    timezone: str
    kpis: KpisOut
    # Always 7 days, oldest first, today last (days without reports are 0).
    daily: list[DayCountOut]
    # The 7 days before `daily`, same order (the dashed comparison line).
    previous_daily: list[DayCountOut]
    channels: ChannelShareOut
    # The busiest-hours heatmap of "Laporan masuk".
    hourly: HourlyOut
    conditions: ConditionsOut
    top_regions: list[RegionCountOut]
    setup: SetupOut


# --- One structure's widgets (roadmap 4.7, D17) -------------------------------------------------


class ChoiceStatOut(BaseModel):
    value: str
    label: str
    count: int
    # Single choice: share of the answers, adding up to 100. Multiple choice: share of the
    # reports that answered (they may pick several, so these do not add up to 100).
    percent: int


class NumberStatOut(BaseModel):
    count: int
    sum: float
    avg: float
    min: float
    max: float


class FieldStatOut(BaseModel):
    """One choice or number field of the structure and what its answers add up to."""

    key: str
    label: str
    type: Literal["single_choice", "multi_choice", "number"]
    role: str | None
    unit: str | None
    answered: int  # reports in the range with an answer
    choices: list[ChoiceStatOut] | None = None  # choice fields
    numbers: NumberStatOut | None = None  # number fields (null without answers)


class FormRefOut(BaseModel):
    id: uuid.UUID
    name: str
    version: int
    # From the wizard's template (form settings): picks the sector layout (roadmap 11.3a).
    sector_code: str | None = None
    template_code: str | None = None
    # The current version has a location field: the dashboard may show a map.
    has_location: bool = False


class FormKpisOut(BaseModel):
    """The structure's headline numbers over the range (roadmap 11.3a)."""

    # Reports in the same span just before, up to the same time of day.
    previous_total: int
    delta_pct: float | None
    # Workers with at least one report of this structure in the range.
    workers_reporting: int
    complete_percent: int | None
    needs_review: int


WidgetType = Literal[
    "form_kpis", "form_daily", "regions", "form_latest", "map", "composition", "measure"
]
MAX_WIDGETS = 40


class WidgetIn(BaseModel):
    """One widget of a structure's dashboard. `composition` names a choice field, `measure` a
    number field; `map` may name the single choice that colours it. Other keys are ignored."""

    type: WidgetType
    field: str | None = Field(default=None, max_length=64)
    mode: Literal["regions", "points", "heat"] | None = None
    color_by: str | None = Field(default=None, max_length=64)


class FormDashboardOut(BaseModel):
    """Data for generic widgets of one structure: counts, trend, and every choice and number
    field in the order of its current version."""

    as_of: datetime
    timezone: str
    range: DashboardRange
    form: FormRefOut
    total: int  # reports in the range
    daily: list[DayCountOut]  # last 7 days, today last (ignores `range`)
    fields: list[FieldStatOut]
    top_regions: list[RegionCountOut]
    kpis: FormKpisOut | None = None
    # Widgets an admin arranged (11.3b), without those naming a field the structure dropped;
    # null: the sector's default layout.
    layout: list[WidgetIn] | None = None


# --- Map (roadmap 5.2) ---------------------------------------------------------------------------


class MapValueOut(BaseModel):
    """One value of the field that colours the map, with its count in the range."""

    value: str  # option value, or "unknown" (no answer)
    label: str
    count: int


class MapColorFieldOut(BaseModel):
    # "condition" for the crop condition (alert threshold), "choice" for any other single choice.
    kind: Literal["condition", "choice"]
    key: str
    label: str
    values: list[MapValueOut]


class MapRegionOut(BaseModel):
    region_id: uuid.UUID  # a regency
    name: str
    centroid: list[float] | None  # [lng, lat]
    count: int
    by_value: dict[str, int]
    # The value the region is drawn with: the alert colour for conditions, else the most common.
    color: str
    latest_report_id: uuid.UUID | None


class MapPointOut(BaseModel):
    id: uuid.UUID
    lat: float
    lng: float
    value: str | None
    # GPS accuracy unknown or worse than 50 m: drawn hollow, "akurasi tidak pasti".
    approximate: bool


class ReportMapOut(BaseModel):
    range: DashboardRange
    total: int  # reports in the range (after filters)
    located: int  # of which with coordinates
    color_field: MapColorFieldOut | None
    regions: list[MapRegionOut]
    points: list[MapPointOut]  # newest first, at most 2.000
    truncated: bool
    # "regions_only": a health structure; no points, regions under 5 reports left out.
    privacy: Literal["full", "regions_only"]
    hidden_regions: int


class BoundaryFeatureOut(BaseModel):
    type: Literal["Feature"] = "Feature"
    id: uuid.UUID
    properties: dict[str, str]
    geometry: dict[str, object]


class BoundariesOut(BaseModel):
    """Simplified regency outlines as a GeoJSON FeatureCollection, for the map's region layer."""

    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[BoundaryFeatureOut]


# --- Field monitoring (Pantauan Lapangan, roadmap 5.2) ------------------------------------------

FieldTone = Literal["healthy", "attention", "infected", "inactive"]
FieldGroup = Literal["active", "needs", "inactive"]


class FieldLatestOut(BaseModel):
    """A worker's newest report in the range. No coordinates for health structures (B-XXX)."""

    report_id: uuid.UUID
    code: str
    form_name: str
    condition: Literal["healthy", "attention", "infected"] | None
    received_at: datetime
    region: str | None
    lat: float | None
    lng: float | None
    approximate: bool


class FieldWorkerOut(BaseModel):
    id: uuid.UUID
    name: str
    channel: Literal["telegram", "whatsapp"]
    region: str | None  # where the worker is registered
    last_active_at: datetime | None
    reports: int  # in the range
    # Colour of the pin: the newest report's condition (healthy without one), or inactive.
    tone: FieldTone
    # List tab: needs = newest report needs attention or is infected; inactive = nothing in range.
    group: FieldGroup
    latest: FieldLatestOut | None


class FieldKpisOut(BaseModel):
    workers_active: int  # active workers with a report in the range
    workers_total: int
    # Workers with a report in the same span just before, up to the same time of day.
    workers_active_before: int
    reports: int
    reports_delta_pct: float | None
    whatsapp_pct: int
    telegram_pct: int
    cases: int  # reports needing attention or infected
    infected: int
    districts: int  # districts with a report in the range
    regencies: int


class FieldGroupCountsOut(BaseModel):
    all: int
    active: int
    needs: int
    inactive: int


class FieldMonitorOut(BaseModel):
    range: DashboardRange
    kpis: FieldKpisOut
    counts: FieldGroupCountsOut
    legend: dict[FieldTone, int]
    workers: list[FieldWorkerOut]  # newest activity first, at most 500


# --- Layouts and the opening dashboard (roadmap 11.3b, D17) ------------------------------------


class DashboardLayoutIn(BaseModel):
    widgets: list[WidgetIn] = Field(min_length=1, max_length=MAX_WIDGETS)


class DashboardLayoutOut(BaseModel):
    form_id: uuid.UUID
    # Null: no layout saved, the dashboard uses its sector's default.
    widgets: list[WidgetIn] | None
    updated_at: datetime | None = None


class DashboardSettingsIn(BaseModel):
    # Null: open on every structure together.
    default_form_id: uuid.UUID | None = None


class DashboardSettingsOut(BaseModel):
    default_form_id: uuid.UUID | None
