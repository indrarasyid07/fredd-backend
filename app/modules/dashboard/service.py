"""The dashboard summary (dashboard.md "Definisi angka"). KPIs, the 7-day chart and the
channel split ignore `range`; conditions and top regions follow it. Cached 15 seconds per
(workspace, range) in Redis: a new report shows within 15 seconds. Dropping the cache on
`report.created` comes with the event stream (roadmap 6.1), the module that publishes it."""

import logging
import uuid
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis
from app.core.time import now_utc
from app.modules.dashboard import layouts, repository
from app.modules.dashboard.schemas import (
    ChannelShareOut,
    ChoiceStatOut,
    CompletionOut,
    ConditionCountOut,
    ConditionsOut,
    DashboardRange,
    DashboardSummaryOut,
    DayCountOut,
    FieldStatOut,
    FormDashboardOut,
    FormKpisOut,
    FormRefOut,
    HourlyOut,
    KpisOut,
    MonitoredLandOut,
    NumberStatOut,
    RegionCountOut,
    ReportsTodayOut,
    SetupOut,
    WorkersKpiOut,
)
from app.modules.forms import service as forms
from app.modules.forms.schemas import FieldDefinition
from app.modules.workspaces import service as workspaces

logger = logging.getLogger(__name__)

CACHE_SECONDS = 15
CONDITIONS = ("healthy", "attention", "infected")
RANGE_DAYS = {"today": 1, "7d": 7, "30d": 30}
LAND_DAYS = 30


def _cache_key(workspace_id: uuid.UUID, range_: str) -> str:
    return f"dashboard:summary:{workspace_id}:{range_}"


async def forget(workspace_id: uuid.UUID) -> None:
    """Drop the cached summaries after a new report (Redis down: they expire on their own)."""
    try:
        await redis.delete(*(_cache_key(workspace_id, r) for r in RANGE_DAYS))
    except RedisError:
        logger.warning("dashboard cache not cleared: redis unavailable")


async def summary(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    range_: DashboardRange = "today",
    *,
    now: datetime | None = None,
) -> DashboardSummaryOut:
    if now is None:
        cached = await _cached(workspace_id, range_)
        if cached is not None:
            return cached
    result = await _compute(db, workspace_id, range_, now or now_utc())
    if now is None:
        try:
            await redis.set(
                _cache_key(workspace_id, range_), result.model_dump_json(), ex=CACHE_SECONDS
            )
        except RedisError:
            logger.warning("dashboard cache not stored: redis unavailable")
    return result


async def _cached(workspace_id: uuid.UUID, range_: str) -> DashboardSummaryOut | None:
    try:
        raw = await redis.get(_cache_key(workspace_id, range_))
    except RedisError:
        return None
    if not raw:
        return None
    try:
        return DashboardSummaryOut.model_validate_json(raw)
    except ValidationError:  # cached by an older version of the summary: compute it again
        return None


async def _compute(
    db: AsyncSession, workspace_id: uuid.UUID, range_: DashboardRange, now: datetime
) -> DashboardSummaryOut:
    tz_name = await workspaces.get_timezone_name(db, workspace_id)
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)
    today = datetime.combine(local_now.date(), datetime.min.time(), tz)
    day = timedelta(days=1)

    value = await repository.count_between(db, workspace_id, today, now)
    yesterday = await repository.count_between(db, workspace_id, today - day, now - day)

    week_start = today - 6 * day
    per_day = await repository.count_per_day(db, workspace_id, tz_name, week_start - 7 * day, now)
    dates = [(today - (6 - i) * day).date() for i in range(7)]
    previous_dates = [d - timedelta(days=7) for d in dates]
    daily = [DayCountOut(date=d, count=per_day.get(d, 0)) for d in dates]
    previous = [DayCountOut(date=d, count=per_day.get(d, 0)) for d in previous_dates]

    channels = await repository.count_per_channel(db, workspace_id, week_start, now)
    per_hour = await repository.count_per_hour(db, workspace_id, tz_name, today - day, now)
    hourly = HourlyOut(
        yesterday=[per_hour.get(((today - day).date(), h), 0) for h in range(24)],
        today=[per_hour.get((today.date(), h), 0) for h in range(24)],
    )
    whatsapp, telegram = largest_remainder(
        [channels.get("whatsapp", 0), channels.get("telegram", 0)]
    )

    total_workers, active_workers = await repository.worker_counts(db, workspace_id, today, now)
    area, points, regencies = await repository.monitored_land(
        db, workspace_id, today - (LAND_DAYS - 1) * day, now
    )
    complete, reports_today = await repository.completion(db, workspace_id, today, now)
    blurry = await repository.blurry_refused(db, workspace_id, today, now)

    range_start = today - (RANGE_DAYS[range_] - 1) * day
    by_condition = await repository.count_per_condition(db, workspace_id, range_start, now)
    counts = [by_condition.get(c, 0) for c in CONDITIONS]
    percents = largest_remainder(counts)
    infected = await repository.top_regencies(
        db, workspace_id, range_start, now, condition="infected", limit=2
    )
    top = await repository.top_regencies(
        db, workspace_id, range_start, now, condition=None, limit=3
    )
    form_created, test_run_done, has_workers, has_reports = await repository.setup_flags(
        db, workspace_id
    )

    return DashboardSummaryOut(
        as_of=local_now,
        timezone=tz_name,
        kpis=KpisOut(
            reports_today=ReportsTodayOut(
                value=value,
                yesterday_same_time=yesterday,
                delta_pct=_delta(value, yesterday),
                trend=[d.count for d in daily],
            ),
            workers=WorkersKpiOut(
                active=active_workers,
                total=total_workers,
                not_reported=total_workers - active_workers,
            ),
            monitored_land=MonitoredLandOut(
                area_ha=float(area.quantize(Decimal("0.1"))), points=points, regencies=regencies
            ),
            completion=CompletionOut(
                percent=round(complete * 100 / reports_today) if reports_today else None,
                blurry_rejected=blurry,
            ),
        ),
        daily=daily,
        previous_daily=previous,
        channels=ChannelShareOut(whatsapp=whatsapp, telegram=telegram),
        hourly=hourly,
        conditions=ConditionsOut(
            range=range_,
            total=sum(counts),
            items=[
                ConditionCountOut(key=key, count=n, percent=p)
                for key, n, p in zip(CONDITIONS, counts, percents, strict=True)
            ],
            unknown=by_condition.get(None, 0),
            top_infected_regions=[_region(r) for r in infected],
        ),
        top_regions=[_region(r) for r in top],
        setup=SetupOut(
            form_created=form_created,
            test_run_done=test_run_done,
            channel_and_worker=has_workers,
            has_reports=has_reports,
        ),
    )


def delta_pct(today: int, yesterday: int) -> float | None:
    """(now − before) ÷ before × 100, one decimal; null when there was nothing before."""
    return _delta(today, yesterday)


def _delta(today: int, yesterday: int) -> float | None:
    if yesterday == 0:
        return None
    change = Decimal(today - yesterday) * 100 / Decimal(yesterday)
    return float(change.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def largest_remainder(counts: list[int]) -> list[int]:
    """Whole percents adding up to exactly 100 (all 0 when every count is 0)."""
    total = sum(counts)
    if total == 0:
        return [0] * len(counts)
    exact = [n * 100 / total for n in counts]
    floors = [int(x) for x in exact]
    by_remainder = sorted(range(len(counts)), key=lambda i: exact[i] - floors[i], reverse=True)
    for i in by_remainder[: 100 - sum(floors)]:
        floors[i] += 1
    return floors


def _region(row: tuple[uuid.UUID, str, int]) -> RegionCountOut:
    region_id, name, count = row
    return RegionCountOut(region_id=region_id, name=name, count=count)


# --- One structure (roadmap 4.7, D17) -----------------------------------------------------------

_WIDGET_TYPES = ("single_choice", "multi_choice", "number")


async def form_dashboard(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    form_id: uuid.UUID,
    range_: DashboardRange = "today",
    *,
    now: datetime | None = None,
) -> FormDashboardOut:
    """Every choice and number field of a structure, aggregated over the range. Labels and
    order come from its current version; answers from older versions count by field key."""
    form = await forms.get_form(db, workspace_id, form_id)  # another workspace's: 404
    version_id = form.current_version_id
    fields: list[FieldDefinition] = []
    version_number = 0
    has_location = False
    layout = None
    if version_id is not None:
        version = await forms.get_version_definition(db, workspace_id, version_id)
        fields = [f for f in version.definition.fields if f.type in _WIDGET_TYPES]
        layout = await layouts.stored_widgets(
            db, workspace_id, form_id, list(version.definition.fields)
        )
        has_location = any(f.type == "location" for f in version.definition.fields)
        version_number = version.version
    settings = form.settings or {}

    now = now or now_utc()
    tz_name = await workspaces.get_timezone_name(db, workspace_id)
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)
    today = datetime.combine(local_now.date(), datetime.min.time(), tz)
    day = timedelta(days=1)
    start = today - (RANGE_DAYS[range_] - 1) * day

    total = await repository.count_between(db, workspace_id, start, now, form_id)
    per_day = await repository.count_per_day(
        db, workspace_id, tz_name, today - 6 * day, now, form_id
    )
    choices, answered = await repository.choice_counts(db, workspace_id, form_id, start, now)
    numbers = await repository.number_stats(db, workspace_id, form_id, start, now)
    top = await repository.top_regencies(
        db, workspace_id, start, now, condition=None, limit=3, form_id=form_id
    )
    # The same span just before, up to the same time of day.
    span = timedelta(days=RANGE_DAYS[range_])
    previous = await repository.count_between(db, workspace_id, start - span, now - span, form_id)
    _, complete, review, workers = await repository.form_kpis(db, workspace_id, form_id, start, now)

    out: list[FieldStatOut] = []
    for f in fields:
        if f.type == "number":
            stats = numbers.get(f.key)
            out.append(
                FieldStatOut(
                    key=f.key,
                    label=f.label,
                    type="number",
                    role=f.role,
                    unit=f.unit,
                    answered=stats[0] if stats else 0,
                    numbers=NumberStatOut(
                        count=stats[0],
                        sum=_round(stats[1]),
                        avg=_round(stats[2]),
                        min=_round(stats[3]),
                        max=_round(stats[4]),
                    )
                    if stats
                    else None,
                )  # fmt: skip
            )
            continue
        out.append(
            FieldStatOut(
                key=f.key,
                label=f.label,
                type=f.type,  # type: ignore[arg-type]
                role=f.role,
                unit=f.unit,
                answered=answered.get(f.key, 0),
                choices=_choices(f, choices, answered.get(f.key, 0)),
            )  # fmt: skip
        )
    return FormDashboardOut(
        as_of=local_now,
        timezone=tz_name,
        range=range_,
        form=FormRefOut(
            id=form.id,
            name=form.name,
            version=version_number,
            sector_code=settings.get("sector_code"),
            template_code=settings.get("template_code"),
            has_location=has_location,
        ),
        total=total,
        daily=[
            DayCountOut(date=d, count=per_day.get(d, 0))
            for d in ((today - (6 - i) * day).date() for i in range(7))
        ],
        fields=out,
        top_regions=[_region(r) for r in top],
        kpis=FormKpisOut(
            previous_total=previous,
            delta_pct=_delta(total, previous),
            workers_reporting=workers,
            complete_percent=round(complete * 100 / total) if total else None,
            needs_review=review,
        ),
        layout=layout,
    )


def _choices(
    f: FieldDefinition, counts: dict[tuple[str, str], int], answered: int
) -> list[ChoiceStatOut]:
    """Every option in the version's order (0 when unchosen), then values only older versions
    had, labelled by their value."""
    labels = {o.value: o.label for o in f.options}
    values = list(labels) + sorted(v for (key, v) in counts if key == f.key and v not in labels)
    found = [counts.get((f.key, v), 0) for v in values]
    if f.type == "single_choice":
        percents = largest_remainder(found)
    else:
        percents = [round(n * 100 / answered) if answered else 0 for n in found]
    return [
        ChoiceStatOut(value=v, label=labels.get(v, v), count=n, percent=p)
        for v, n, p in zip(values, found, percents, strict=True)
    ]


def _round(value: Decimal) -> float:
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
