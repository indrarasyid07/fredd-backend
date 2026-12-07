"""Pilot results (B-XXX): the numbers a 60-day pilot is judged by, for one structure.

- joined: the structure's assignments (workers who left still count: they joined the pilot);
- completion: reports ÷ (reports + drafts archived unfinished), since the start;
- time to first report: median from a worker's assignment to their first report;
- weekly retention: of the workers joined by the end of week N, those who reported in week N;
- drop-off: archived drafts grouped by the field being asked when they were abandoned.

Rejected reports do not count, as on the dashboard. Weeks are seven local days from the start.
"""

import uuid
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.analytics.schemas import PilotDropOffOut, PilotResultsOut, PilotWeekOut
from app.modules.forms import service as forms
from app.modules.workspaces import service as workspaces

MAX_WEEKS = 26

_JOINS = """
select a.extension_worker_id as worker, a.created_at as joined_at
from form_assignments a
where a.workspace_id = :ws and a.form_id = :form
"""

_REPORTS = """
select x.extension_worker_id as worker, x.received_at
from reports x
where x.workspace_id = :ws and x.form_id = :form and x.review_status <> 'rejected'
and x.received_at >= :start and x.received_at < :end
"""

_ARCHIVED = """
select coalesce(e.details ->> 'step', '') as step, count(*) as n
from activity_events e
join conversations c on c.id = e.conversation_id
where e.workspace_id = :ws and c.form_id = :form and e.type = 'draft_archived'
and e.occurred_at >= :start and e.occurred_at < :end
group by 1
"""


async def _rows(db: AsyncSession, sql: str, params: dict[str, Any]) -> list[Any]:
    return list((await db.execute(text(sql), params)).all())


def _percent(part: int, whole: int) -> int | None:
    return round(part * 100 / whole) if whole else None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


async def results(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    form_id: uuid.UUID,
    start: date | None = None,
    now: datetime | None = None,
) -> PilotResultsOut:
    form = await forms.get_form(db, workspace_id, form_id)
    tz_name = await workspaces.get_timezone_name(db, workspace_id)
    tz = ZoneInfo(tz_name)
    now = now or now_utc()
    base = {"ws": workspace_id, "form": form_id}

    joins = await _rows(db, _JOINS, base)
    first = min((j.joined_at for j in joins), default=now)
    day: date = start if start is not None else first.astimezone(tz).date()
    start_at = datetime.combine(day, datetime.min.time(), tz)
    window = {**base, "start": start_at, "end": now}

    reports = await _rows(db, _REPORTS, window)
    archived = await _rows(db, _ARCHIVED, window)
    abandoned = sum(int(r.n) for r in archived)

    joined_at = {j.worker: j.joined_at for j in joins}
    first_report: dict[uuid.UUID, datetime] = {}
    for r in reports:
        if r.worker not in first_report or r.received_at < first_report[r.worker]:
            first_report[r.worker] = r.received_at
    waits = [
        max((at - joined_at[w]).total_seconds(), 0) / 60
        for w, at in first_report.items()
        if w in joined_at
    ]
    median = _median(waits)

    weeks: list[PilotWeekOut] = []
    elapsed = max((now - start_at).days, 0)
    for i in range(min(elapsed // 7 + 1, MAX_WEEKS)):
        w_start, w_end = start_at + timedelta(days=7 * i), start_at + timedelta(days=7 * (i + 1))
        on = {w for w, at in joined_at.items() if at < w_end}
        active = {r.worker for r in reports if w_start <= r.received_at < w_end and r.worker in on}
        weeks.append(
            PilotWeekOut(
                week=i + 1,
                start=w_start.date(),
                joined=len(on),
                reporting=len(active),
                percent=_percent(len(active), len(on)),
            )
        )

    labels: dict[str, str] = {}
    if form.current_version_id is not None:
        current = await forms.get_version_definition(db, workspace_id, form.current_version_id)
        labels = {f.key: f.label for f in current.definition.fields}
    drop_off = sorted(
        (
            PilotDropOffOut(
                field_key=r.step,
                label=labels.get(r.step) or r.step or "Tidak diketahui",
                drafts=int(r.n),
            )
            for r in archived
        ),
        key=lambda d: -d.drafts,
    )

    return PilotResultsOut(
        form_id=form.id,
        form_name=form.name,
        timezone=tz_name,
        start=day,
        as_of=now,
        joined=len(joins),
        reporting=len(first_report),
        reports=len(reports),
        abandoned=abandoned,
        completion_percent=_percent(len(reports), len(reports) + abandoned),
        median_minutes_to_first_report=round(median) if median is not None else None,
        weeks=weeks,
        drop_off=drop_off,
    )
