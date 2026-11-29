"""Response shapes of /analytics/* (roadmap 11.3). Every number is computed here; the screen only
formats (B-044)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

AnalyticsPeriod = Literal["7d", "30d", "90d"]
AnalyticsChannel = Literal["whatsapp", "telegram"]


class ReportsKpiOut(BaseModel):
    value: int
    previous: int
    """Same length window right before the period."""
    delta_pct: float | None
    """Null when the previous window had no report."""


class IncidentsKpiOut(BaseModel):
    value: int
    """Reports whose condition is `infected`."""
    percent: int | None
    previous_percent: int | None


class ShareKpiOut(BaseModel):
    percent: int | None
    """Null when there is nothing to measure in the period."""
    previous_percent: int | None


class AutomationKpiOut(ShareKpiOut):
    conversations: int
    """Conversations that produced a report in the period."""


class ResponseKpiOut(BaseModel):
    median_seconds: float | None
    """Median time from a worker's message to Fluctuz's next reply (replies within 5 minutes)."""


class AnalyticsKpisOut(BaseModel):
    reports: ReportsKpiOut
    incidents: IncidentsKpiOut
    compliance: ShareKpiOut
    automation: AutomationKpiOut
    response: ResponseKpiOut


class KeyCountOut(BaseModel):
    key: str
    count: int
    percent: int


class AnalyticsConditionsOut(BaseModel):
    total: int
    """Reports with a known condition; `percent` adds up to 100 over these."""
    unknown: int
    items: list[KeyCountOut]


class AnalyticsChannelsOut(BaseModel):
    total: int
    items: list[KeyCountOut]


class RegionOptionOut(BaseModel):
    id: uuid.UUID
    name: str


class AnalyticsSummaryOut(BaseModel):
    as_of: datetime
    timezone: str
    period: AnalyticsPeriod
    start_date: date
    end_date: date
    kpis: AnalyticsKpisOut
    conditions: AnalyticsConditionsOut
    channels: AnalyticsChannelsOut
    regions: list[RegionOptionOut]
    """Regencies that have reports in this workspace: the options of the region filter."""


class TrendDayOut(BaseModel):
    date: date
    count: int
    incidents: int


class HeatWeekOut(BaseModel):
    start: date
    end: date


class HeatRowOut(BaseModel):
    id: uuid.UUID
    name: str
    values: list[int]
    """Reports per week, one per entry of `weeks`."""
    total: int


class HeatmapOut(BaseModel):
    level: Literal["regency", "district"]
    """Regencies, or the districts of the regency picked in the region filter."""
    weeks: list[HeatWeekOut]
    rows: list[HeatRowOut]


class AnalyticsTrendsOut(BaseModel):
    as_of: datetime
    timezone: str
    period: AnalyticsPeriod
    daily: list[TrendDayOut]
    heatmap: HeatmapOut


class WorkerRankOut(BaseModel):
    id: uuid.UUID
    name: str
    region_name: str | None
    reports: int
    report_days: int
    """Days of the period with at least one report."""
    eligible_days: int
    """Days of the period since the worker joined."""
    compliance_percent: int | None
    completeness_percent: int | None
    """Complete reports (every required answer) among the worker's reports."""


class AnalyticsWorkersOut(BaseModel):
    period: AnalyticsPeriod
    active_total: int
    items: list[WorkerRankOut]
