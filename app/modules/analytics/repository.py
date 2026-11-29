"""Aggregates for /analytics/* (read only). Every query is filtered by the session's workspace and
skips rejected reports, like the dashboard. A report's channel is its worker's (Telegram id or
not) and its area is its regency (a district's parent), as on the dashboard."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_CHANNEL = "case when w.telegram_user_id is null then 'whatsapp' else 'telegram' end"
_REGENCY_ID = "case when r.level = 'district' then p.id else r.id end"
_REGENCY_NAME = "case when r.level = 'district' then p.value else r.value end"


@dataclass(frozen=True)
class Filters:
    workspace_id: uuid.UUID
    form_id: uuid.UUID | None = None
    region_id: uuid.UUID | None = None
    """A regency (or a district): reports in it or in its districts."""
    channel: str | None = None

    def params(self, start: datetime, end: datetime, **extra: Any) -> dict[str, Any]:
        return {
            "ws": self.workspace_id,
            "form": self.form_id,
            "region": self.region_id,
            "channel": self.channel,
            "start": start,
            "end": end,
            **extra,
        }


# Reports of the window that pass the filters, with their channel and regency.
_BASE = f"""
with base as (
    select x.id, x.form_id, x.extension_worker_id, x.conversation_id, x.condition, x.complete,
        x.received_at, {_CHANNEL} as channel,
        {_REGENCY_ID} as regency_id, {_REGENCY_NAME} as regency_name,
        case when r.level = 'district' then r.id end as district_id,
        case when r.level = 'district' then r.value end as district_name
    from reports x
    join extension_workers w on w.id = x.extension_worker_id
    left join reference_data r on r.id = x.region_id
    left join reference_data p on p.id = r.parent_id
    where x.workspace_id = :ws and x.review_status <> 'rejected'
    and x.received_at >= :start and x.received_at < :end
    and (cast(:form as uuid) is null or x.form_id = :form)
    and (cast(:channel as text) is null or {_CHANNEL} = :channel)
    and (cast(:region as uuid) is null or x.region_id = :region or r.parent_id = :region)
)
"""


async def totals(
    db: AsyncSession, f: Filters, start: datetime, end: datetime
) -> tuple[int, int, int, int]:
    """(reports, infected, reports with a known condition, conversations behind them)."""
    row = await db.execute(
        text(
            _BASE + "select count(*), count(*) filter (where condition = 'infected'), "
            "count(condition), count(distinct conversation_id) from base"
        ),
        f.params(start, end),
    )
    total, infected, known, conversations = row.one()
    return int(total), int(infected), int(known), int(conversations)


async def per_day(
    db: AsyncSession, f: Filters, tz: str, start: datetime, end: datetime
) -> dict[date, tuple[int, int]]:
    """Per local day: (reports, infected)."""
    rows = await db.execute(
        text(
            _BASE + "select (received_at at time zone :tz)::date as day, count(*), "
            "count(*) filter (where condition = 'infected') from base group by day"
        ),
        f.params(start, end, tz=tz),
    )
    return {day: (int(n), int(bad)) for day, n, bad in rows.all()}


async def per_condition(
    db: AsyncSession, f: Filters, start: datetime, end: datetime
) -> dict[str | None, int]:
    rows = await db.execute(
        text(_BASE + "select condition, count(*) from base group by condition"),
        f.params(start, end),
    )
    return {condition: int(n) for condition, n in rows.all()}


async def per_channel(
    db: AsyncSession, f: Filters, start: datetime, end: datetime
) -> dict[str, int]:
    rows = await db.execute(
        text(_BASE + "select channel, count(*) from base group by channel"),
        f.params(start, end),
    )
    return {channel: int(n) for channel, n in rows.all()}


async def per_area_week(
    db: AsyncSession,
    f: Filters,
    tz: str,
    start: datetime,
    end: datetime,
    first_day: date,
    *,
    districts: bool,
) -> list[tuple[uuid.UUID, str, int, int]]:
    """(area id, area name, week index from `first_day`, reports). Areas are regencies, or
    districts when `districts` (reports without a district are left out)."""
    area_id, area_name = (
        ("district_id", "district_name") if districts else ("regency_id", "regency_name")
    )
    rows = await db.execute(
        text(
            _BASE + f"select {area_id}, {area_name}, "
            "((received_at at time zone :tz)::date - cast(:first_day as date)) / 7 as week, "
            f"count(*) from base where {area_id} is not null group by 1, 2, 3"
        ),
        f.params(start, end, tz=tz, first_day=first_day),
    )
    return [(aid, name, int(week), int(n)) for aid, name, week, n in rows.all()]


async def taken_over_conversations(
    db: AsyncSession, f: Filters, start: datetime, end: datetime
) -> int:
    """Conversations behind the window's reports that an admin took over in the window."""
    row = await db.execute(
        text(
            _BASE + "select count(distinct b.conversation_id) from base b "
            "where b.conversation_id is not null and exists ("
            "  select 1 from activity_events e where e.workspace_id = :ws"
            "  and e.conversation_id = b.conversation_id and e.type = 'taken_over'"
            "  and e.occurred_at >= :start and e.occurred_at < :end)"
        ),
        f.params(start, end),
    )
    return int(row.scalar_one())


async def median_reply_seconds(
    db: AsyncSession, f: Filters, start: datetime, end: datetime
) -> float | None:
    """Median seconds from a worker's message to the next reply in its conversation, among
    replies within 5 minutes (longer gaps are a person, not the bot). The region filter does not
    apply: messages have no place."""
    row = await db.execute(
        text(
            "select percentile_cont(0.5) within group ("
            "  order by extract(epoch from o.created_at - i.created_at)) "
            "from messages i "
            "join conversations c on c.id = i.conversation_id "
            "join channels ch on ch.id = i.channel_id "
            "join lateral (select m.created_at from messages m "
            "  where m.conversation_id = i.conversation_id and m.direction = 'out' "
            "  and m.created_at >= i.created_at order by m.created_at limit 1) o on true "
            "where i.workspace_id = :ws and c.workspace_id = :ws and i.direction = 'in' "
            "and i.created_at >= :start and i.created_at < :end "
            "and o.created_at - i.created_at < interval '5 minutes' "
            "and (cast(:form as uuid) is null or c.form_id = :form) "
            "and (cast(:channel as text) is null or ch.type = :channel)"
        ),
        f.params(start, end),
    )
    value = row.scalar_one()
    return None if value is None else float(value)


@dataclass(frozen=True)
class WorkerRow:
    id: uuid.UUID
    name: str
    region_name: str | None
    reports: int
    complete: int
    report_days: int
    eligible_days: int


async def workers(
    db: AsyncSession,
    f: Filters,
    tz: str,
    start: datetime,
    end: datetime,
    first_day: date,
    last_day: date,
) -> list[WorkerRow]:
    """Active workers who had joined by the end of the window (in the filter's channel and region,
    by their own channel and region) with their reports in the window. A worker's eligible days
    run from the later of `first_day` and the day they joined, to `last_day`."""
    rows = await db.execute(
        text(
            _BASE + "select w.id, w.name, r.value, "
            "count(b.id), count(b.id) filter (where b.complete), "
            "count(distinct (b.received_at at time zone :tz)::date), "
            "cast(:last_day as date) - greatest(cast(:first_day as date), "
            "  (coalesce(w.joined_at, w.created_at) at time zone :tz)::date) + 1 "
            "from extension_workers w "
            "left join reference_data r on r.id = w.region_id "
            "left join base b on b.extension_worker_id = w.id "
            "where w.workspace_id = :ws and w.status = 'active' "
            "and coalesce(w.joined_at, w.created_at) < :end "
            f"and (cast(:channel as text) is null or {_CHANNEL} = :channel) "
            "and (cast(:region as uuid) is null or w.region_id = :region "
            "  or r.parent_id = :region) "
            "group by w.id, w.name, r.value, w.joined_at, w.created_at"
        ),
        f.params(start, end, tz=tz, first_day=first_day, last_day=last_day),
    )
    return [
        WorkerRow(wid, name, region, int(n), int(done), int(days), max(int(eligible), 1))
        for wid, name, region, n, done, days, eligible in rows.all()
    ]


async def regencies_with_reports(
    db: AsyncSession, workspace_id: uuid.UUID
) -> list[tuple[uuid.UUID, str]]:
    rows = await db.execute(
        text(
            f"select distinct {_REGENCY_ID} as id, {_REGENCY_NAME} as name from reports x "
            "join reference_data r on r.id = x.region_id "
            "left join reference_data p on p.id = r.parent_id "
            "where x.workspace_id = :ws and x.review_status <> 'rejected' order by name"
        ),
        {"ws": workspace_id},
    )
    return [(rid, name) for rid, name in rows.all() if rid is not None]
