"""Checks on a schedule (fitur umum Fase 4, K4; B-XXX). A structure with `check_every_hours`
expects a report that often from each active worker assigned to it (scope "worker") or about
each active subject of its subject kind (scope "subject"). A cron opens one `missed_check`
finding when the time since the last report (or since joining / being added) runs past the
interval, and not again until a new report resets the clock."""

import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.findings import service

_FORMS = """
with sched as (
    select f.id, f.workspace_id, f.name, f.current_version_id,
        (f.settings->>'check_every_hours')::int as hours
    from forms f
    where f.status = 'active' and jsonb_typeof(f.settings->'check_every_hours') = 'number'
    and coalesce(f.settings->>'check_scope', 'worker') = :scope
)
"""

_WORKERS = (
    _FORMS
    + """
, due as (
    select s.workspace_id, s.id as form_id, s.name as form_name, s.hours,
        a.extension_worker_id as target_id, w.name as target_name,
        max(r.received_at) as last_report, min(a.created_at) as joined
    from sched s
    join form_assignments a on a.form_id = s.id and a.status = 'active'
    join extension_workers w on w.id = a.extension_worker_id and w.status = 'active'
    left join reports r on r.form_id = s.id and r.extension_worker_id = a.extension_worker_id
        and r.review_status <> 'rejected'
    group by s.workspace_id, s.id, s.name, s.hours, a.extension_worker_id, w.name
)
select * from due d
where greatest(d.joined, coalesce(d.last_report, d.joined))
    < cast(:now as timestamptz) - make_interval(hours => d.hours)
and not exists (
    select 1 from findings x where x.form_id = d.form_id and x.extension_worker_id = d.target_id
    and x.source = 'missed_check' and x.created_at > coalesce(d.last_report, d.joined)
)
"""
)

_SUBJECTS = (
    _FORMS
    + """
, kinds as (
    select s.*, (
        select x->>'subject_kind'
        from form_versions v, jsonb_array_elements(v.definition->'fields') x
        where v.id = s.current_version_id and x->>'role' = 'subject' limit 1
    ) as kind
    from sched s
), due as (
    select k.workspace_id, k.id as form_id, k.name as form_name, k.hours,
        sj.id as target_id, sj.name as target_name,
        max(r.received_at) as last_report, sj.created_at as joined
    from kinds k
    join subjects sj on sj.workspace_id = k.workspace_id and sj.kind = k.kind
        and sj.status = 'active'
    left join reports r on r.form_id = k.id and r.subject_id = sj.id
        and r.review_status <> 'rejected'
    group by k.workspace_id, k.id, k.name, k.hours, sj.id, sj.name, sj.created_at
)
select * from due d
where greatest(d.joined, coalesce(d.last_report, d.joined))
    < cast(:now as timestamptz) - make_interval(hours => d.hours)
and not exists (
    select 1 from findings x where x.form_id = d.form_id and x.subject_id = d.target_id
    and x.source = 'missed_check' and x.created_at > coalesce(d.last_report, d.joined)
)
"""
)

_TZ = text("select coalesce(timezone, 'Asia/Jakarta') from workspaces where id = :id")


async def _since(db: AsyncSession, workspace_id: uuid.UUID, at: datetime | None) -> str:
    if at is None:
        return "sejak ditambahkan"
    tz = ZoneInfo(await db.scalar(_TZ, {"id": workspace_id}) or "Asia/Jakarta")
    return "sejak " + at.astimezone(tz).strftime("%d/%m %H.%M")


async def open_missed_checks(db: AsyncSession, now: datetime | None = None) -> int:
    """Cron (every 15 minutes): open the findings for checks that are overdue now. Returns how
    many were opened."""
    at = now or now_utc()
    opened = 0
    for scope, sql in (("worker", _WORKERS), ("subject", _SUBJECTS)):
        result = await db.execute(text(sql), {"scope": scope, "now": at})
        rows: list[Any] = list(result.mappings().all())
        for r in rows:
            since = await _since(db, r["workspace_id"], r["last_report"])
            who = r["target_name"]
            title = (
                f"Pemeriksaan terlewat: {who} belum melapor {r['form_name']} {since}"
                if scope == "worker"
                else f"Pemeriksaan terlewat: {who} belum dilaporkan di {r['form_name']} {since}"
            )
            await service.open_missed(
                db,
                r["workspace_id"],
                form_id=r["form_id"],
                extension_worker_id=r["target_id"] if scope == "worker" else None,
                subject_id=r["target_id"] if scope == "subject" else None,
                title=title,
                detail=f"Jadwal: setiap {r['hours']} jam.",
            )
            opened += 1
    await db.commit()
    return opened
