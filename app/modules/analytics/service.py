"""Laporan & Analitik (roadmap 11.3). A period is the last N local days up to now; its comparison
is the N days right before. Definitions (B-XXX):

- reports: non-rejected reports in the period that pass the filters;
- incidents: those with condition `infected`, as a share of all of them;
- compliance: among active workers, the share of (worker, day) pairs since they joined that have
  at least one report (no reporting schedule exists yet, so every day counts);
- automation: among conversations behind the period's reports, the share no admin took over;
- response: median seconds from a worker's message to the next reply, under 5 minutes.
"""

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.analytics import repository
from app.modules.analytics.repository import Filters
from app.modules.analytics.schemas import (
    AnalyticsChannelsOut,
    AnalyticsConditionsOut,
    AnalyticsKpisOut,
    AnalyticsPeriod,
    AnalyticsSummaryOut,
    AnalyticsTrendsOut,
    AnalyticsWorkersOut,
    AutomationKpiOut,
    HeatmapOut,
    HeatRowOut,
    HeatWeekOut,
    IncidentsKpiOut,
    KeyCountOut,
    RegionOptionOut,
    ReportsKpiOut,
    ResponseKpiOut,
    ShareKpiOut,
    TrendDayOut,
    WorkerRankOut,
)
from app.modules.dashboard.service import delta_pct, largest_remainder
from app.modules.workspaces import service as workspaces

PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90}
CONDITIONS = ("healthy", "attention", "infected")
CHANNELS = ("whatsapp", "telegram")
HEAT_WEEKS = 8
HEAT_ROWS = 6


class _Window:
    """The period in the workspace's time zone: [start, now), its days, and the window before."""

    def __init__(self, tz_name: str, period: AnalyticsPeriod, now: datetime):
        self.tz_name = tz_name
        self.local_now = now.astimezone(ZoneInfo(tz_name))
        self.days = PERIOD_DAYS[period]
        today = datetime.combine(self.local_now.date(), datetime.min.time(), ZoneInfo(tz_name))
        self.today = today
        self.start = today - timedelta(days=self.days - 1)
        self.end = now
        self.previous_start = self.start - timedelta(days=self.days)
        self.first_day = self.start.date()
        self.last_day = self.local_now.date()


async def _window(
    db: AsyncSession, workspace_id: uuid.UUID, period: AnalyticsPeriod, now: datetime | None
) -> _Window:
    tz_name = await workspaces.get_timezone_name(db, workspace_id)
    return _Window(tz_name, period, now or now_utc())


def _percent(part: int, whole: int) -> int | None:
    return round(part * 100 / whole) if whole else None


def _shares(
    counts: dict[str | None, int] | dict[str, int], keys: tuple[str, ...]
) -> list[KeyCountOut]:
    values = [counts.get(k, 0) for k in keys]
    return [
        KeyCountOut(key=k, count=n, percent=p)
        for k, n, p in zip(keys, values, largest_remainder(values), strict=True)
    ]


async def _compliance(
    db: AsyncSession,
    f: Filters,
    w: _Window,
    start: datetime,
    end: datetime,
    first: date,
    last: date,
) -> int | None:
    rows = await repository.workers(db, f, w.tz_name, start, end, first, last)
    return _percent(sum(r.report_days for r in rows), sum(r.eligible_days for r in rows))


async def _automation(
    db: AsyncSession, f: Filters, start: datetime, end: datetime, conversations: int
) -> int | None:
    if not conversations:
        return None
    taken = await repository.taken_over_conversations(db, f, start, end)
    return _percent(conversations - taken, conversations)


async def summary(
    db: AsyncSession,
    f: Filters,
    period: AnalyticsPeriod = "30d",
    *,
    now: datetime | None = None,
) -> AnalyticsSummaryOut:
    w = await _window(db, f.workspace_id, period, now)
    total, infected, _, conversations = await repository.totals(db, f, w.start, w.end)
    before, before_infected, _, before_conversations = await repository.totals(
        db, f, w.previous_start, w.start
    )
    previous_last = w.first_day - timedelta(days=1)
    compliance = await _compliance(db, f, w, w.start, w.end, w.first_day, w.last_day)
    previous_compliance = await _compliance(
        db, f, w, w.previous_start, w.start, w.previous_start.date(), previous_last
    )
    by_condition = await repository.per_condition(db, f, w.start, w.end)
    by_channel = await repository.per_channel(db, f, w.start, w.end)
    regions = await repository.regencies_with_reports(db, f.workspace_id)

    return AnalyticsSummaryOut(
        as_of=w.local_now,
        timezone=w.tz_name,
        period=period,
        start_date=w.first_day,
        end_date=w.last_day,
        kpis=AnalyticsKpisOut(
            reports=ReportsKpiOut(value=total, previous=before, delta_pct=delta_pct(total, before)),
            incidents=IncidentsKpiOut(
                value=infected,
                percent=_percent(infected, total),
                previous_percent=_percent(before_infected, before),
            ),
            compliance=ShareKpiOut(percent=compliance, previous_percent=previous_compliance),
            automation=AutomationKpiOut(
                percent=await _automation(db, f, w.start, w.end, conversations),
                previous_percent=await _automation(
                    db, f, w.previous_start, w.start, before_conversations
                ),
                conversations=conversations,
            ),
            response=ResponseKpiOut(
                median_seconds=await repository.median_reply_seconds(db, f, w.start, w.end)
            ),
        ),
        conditions=AnalyticsConditionsOut(
            total=sum(by_condition.get(c, 0) for c in CONDITIONS),
            unknown=by_condition.get(None, 0),
            items=_shares(by_condition, CONDITIONS),
        ),
        channels=AnalyticsChannelsOut(
            total=sum(by_channel.values()), items=_shares(by_channel, CHANNELS)
        ),
        regions=[RegionOptionOut(id=rid, name=name) for rid, name in regions],
    )


async def trends(
    db: AsyncSession,
    f: Filters,
    period: AnalyticsPeriod = "30d",
    *,
    now: datetime | None = None,
) -> AnalyticsTrendsOut:
    w = await _window(db, f.workspace_id, period, now)
    days = await repository.per_day(db, f, w.tz_name, w.start, w.end)
    daily = []
    for i in range(w.days):
        d = w.first_day + timedelta(days=i)
        count, incidents = days.get(d, (0, 0))
        daily.append(TrendDayOut(date=d, count=count, incidents=incidents))

    # The heatmap always covers the last 8 weeks (7-day blocks ending today).
    heat_first = w.last_day - timedelta(days=HEAT_WEEKS * 7 - 1)
    heat_start = w.today - timedelta(days=HEAT_WEEKS * 7 - 1)
    districts = f.region_id is not None
    cells = await repository.per_area_week(
        db, f, w.tz_name, heat_start, w.end, heat_first, districts=districts
    )
    areas: dict[uuid.UUID, tuple[str, list[int]]] = {}
    for area_id, name, week, n in cells:
        if 0 <= week < HEAT_WEEKS:
            areas.setdefault(area_id, (name, [0] * HEAT_WEEKS))[1][week] += n
    rows = sorted(
        (
            HeatRowOut(id=aid, name=name, values=values, total=sum(values))
            for aid, (name, values) in areas.items()
        ),
        key=lambda r: (-r.total, r.name),
    )[:HEAT_ROWS]
    weeks = [
        HeatWeekOut(
            start=heat_first + timedelta(days=7 * i), end=heat_first + timedelta(days=7 * i + 6)
        )
        for i in range(HEAT_WEEKS)
    ]
    return AnalyticsTrendsOut(
        as_of=w.local_now,
        timezone=w.tz_name,
        period=period,
        daily=daily,
        heatmap=HeatmapOut(level="district" if districts else "regency", weeks=weeks, rows=rows),
    )


async def extension_workers(
    db: AsyncSession,
    f: Filters,
    period: AnalyticsPeriod = "30d",
    *,
    limit: int = 5,
    now: datetime | None = None,
) -> AnalyticsWorkersOut:
    """Active workers ranked by compliance, then reports, then name."""
    w = await _window(db, f.workspace_id, period, now)
    rows = await repository.workers(db, f, w.tz_name, w.start, w.end, w.first_day, w.last_day)
    ranked = sorted(rows, key=lambda r: (-r.report_days / r.eligible_days, -r.reports, r.name))
    return AnalyticsWorkersOut(
        period=period,
        active_total=len(rows),
        items=[
            WorkerRankOut(
                id=r.id,
                name=r.name,
                region_name=r.region_name,
                reports=r.reports,
                report_days=r.report_days,
                eligible_days=r.eligible_days,
                compliance_percent=_percent(r.report_days, r.eligible_days),
                completeness_percent=_percent(r.complete, r.reports),
            )
            for r in ranked[:limit]
        ],
    )
