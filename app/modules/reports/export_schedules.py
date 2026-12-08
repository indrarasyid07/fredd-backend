"""Scheduled downloads (B-XXX; "Laporan terjadwal"). A schedule makes an ordinary export every
day (yesterday) or every week (the 7 days up to yesterday) at a local hour, then emails its
recipients a link to download it in the app. Recipients must be approved members of the
workspace, checked when saved and again when sending; the file never goes out as an attachment.
"""

import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.config import settings
from app.core.time import now_utc
from app.modules.audit import service as audit
from app.modules.forms import service as forms
from app.modules.reports import repository
from app.modules.reports.errors import ExportScheduleNotFound, InvalidExport, TooManySchedules
from app.modules.reports.models import ReportExport, ReportExportSchedule
from app.modules.reports.schemas import (
    CreateExportRequest,
    CreateExportScheduleRequest,
    ExportRange,
    ExportScheduleOut,
    UpdateExportScheduleRequest,
)
from app.modules.workspaces.service import ActiveMember

logger = logging.getLogger(__name__)

MAX_SCHEDULES = 10
BATCH = 50

_MEMBERS = """
select u.id::text as id, u.email from members m join users u on u.id = m.user_id
where m.workspace_id = :ws and m.approved_at is not null and u.id = any(cast(:ids as uuid[]))
"""


def next_run(
    frequency: str, weekday: int | None, hour: int, tz: ZoneInfo, after: datetime
) -> datetime:
    """The first run strictly after `after`, at `hour` local time (and on `weekday`)."""
    local = after.astimezone(tz)
    day = local.date()
    for _ in range(9):
        at = datetime.combine(day, time(hour), tz)
        if at > local and (frequency == "daily" or day.weekday() == weekday):
            return at
        day += timedelta(days=1)
    raise AssertionError("unreachable")


def run_range(frequency: str, run_at: datetime, tz: ZoneInfo) -> tuple[date, date]:
    """Yesterday, or the 7 days up to yesterday, in the workspace's days."""
    yesterday = run_at.astimezone(tz).date() - timedelta(days=1)
    return (yesterday - timedelta(days=6) if frequency == "weekly" else yesterday), yesterday


async def _tz(db: AsyncSession, workspace_id: uuid.UUID) -> ZoneInfo:
    return await repository.get_timezone(db, workspace_id)


async def _recipients(
    db: AsyncSession, workspace_id: uuid.UUID, ids: list[uuid.UUID] | list[str]
) -> dict[str, str]:
    """Approved members among `ids`: user id -> email."""
    if not ids:
        return {}
    rows = await db.execute(text(_MEMBERS), {"ws": workspace_id, "ids": [str(i) for i in ids]})
    return {r.id: r.email for r in rows}


def _out(s: ReportExportSchedule, form_name: str) -> ExportScheduleOut:
    return ExportScheduleOut(
        id=s.id,
        form_id=s.form_id,
        form_name=form_name,
        format=s.format,  # type: ignore[arg-type]  # checked by the table
        frequency=s.frequency,  # type: ignore[arg-type]
        weekday=s.weekday,
        hour=s.hour,
        columns=s.options.get("columns", []),
        anonymize_farmers=bool(s.options.get("anonymize_farmers")),
        recipient_user_ids=[uuid.UUID(i) for i in s.recipient_user_ids],
        active=s.active,
        next_run_at=s.next_run_at,
        last_run_at=s.last_run_at,
        last_export_id=s.last_export_id,
    )


async def _form_name(db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID) -> str:
    return (await forms.get_form(db, workspace_id, form_id)).name


async def list_schedules(db: AsyncSession, member: ActiveMember) -> list[ExportScheduleOut]:
    rows = await db.scalars(
        select(ReportExportSchedule)
        .where(ReportExportSchedule.workspace_id == member.workspace_id)
        .order_by(ReportExportSchedule.created_at)
    )
    return [_out(s, await _form_name(db, s.workspace_id, s.form_id)) for s in rows]


async def _check(
    db: AsyncSession, member: ActiveMember, body: CreateExportScheduleRequest
) -> CreateExportRequest:
    """The export each run will make, checked now like a manual one."""
    from app.modules.reports import report_exports  # imports this module

    if body.frequency == "weekly" and body.weekday is None:
        raise InvalidExport("Pilih hari pengiriman.", field="weekday")
    found = await _recipients(db, member.workspace_id, body.recipient_user_ids)
    if len(found) != len(set(body.recipient_user_ids)):
        raise InvalidExport("Penerima harus anggota organisasi ini.", field="recipient_user_ids")
    request = CreateExportRequest(
        format=body.format,
        range=ExportRange(type="7d"),
        form_id=body.form_id,
        columns=body.columns,
        anonymize_farmers=body.anonymize_farmers,
    )
    await report_exports.check_request(db, member.workspace_id, request)
    return request


async def create_schedule(
    db: AsyncSession, member: ActiveMember, body: CreateExportScheduleRequest
) -> ExportScheduleOut:
    count = await db.scalar(
        select(text("count(*)"))
        .select_from(ReportExportSchedule)
        .where(ReportExportSchedule.workspace_id == member.workspace_id)
    )
    if (count or 0) >= MAX_SCHEDULES:
        raise TooManySchedules()
    await _check(db, member, body)
    tz = await _tz(db, member.workspace_id)
    row = ReportExportSchedule(
        workspace_id=member.workspace_id,
        created_by_user_id=member.member.user_id,
        form_id=body.form_id,
        format=body.format,
        frequency=body.frequency,
        weekday=body.weekday if body.frequency == "weekly" else None,
        hour=body.hour,
        options={
            "columns": [c.model_dump() for c in body.columns],
            "anonymize_farmers": body.anonymize_farmers,
        },
        recipient_user_ids=sorted({str(i) for i in body.recipient_user_ids}),
        next_run_at=next_run(body.frequency, body.weekday, body.hour, tz, now_utc()),
    )
    db.add(row)
    await db.flush()
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="report.export_scheduled",
        target=str(row.id),
        details=body.model_dump(mode="json"),
    )
    await db.commit()
    await db.refresh(row)
    return _out(row, await _form_name(db, row.workspace_id, row.form_id))


async def _get(
    db: AsyncSession, member: ActiveMember, schedule_id: uuid.UUID
) -> ReportExportSchedule:
    row = await db.get(ReportExportSchedule, schedule_id)
    if row is None or row.workspace_id != member.workspace_id:
        raise ExportScheduleNotFound()
    return row


async def update_schedule(
    db: AsyncSession,
    member: ActiveMember,
    schedule_id: uuid.UUID,
    body: UpdateExportScheduleRequest,
) -> ExportScheduleOut:
    row = await _get(db, member, schedule_id)
    if body.active is not None and body.active != row.active:
        row.active = body.active
        if body.active:  # resumed: next slot from now, no backlog
            tz = await _tz(db, row.workspace_id)
            row.next_run_at = next_run(row.frequency, row.weekday, row.hour, tz, now_utc())
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="report.export_schedule_updated",
        target=str(row.id),
        details=body.model_dump(mode="json", exclude_none=True),
    )
    await db.commit()
    await db.refresh(row)
    return _out(row, await _form_name(db, row.workspace_id, row.form_id))


async def delete_schedule(db: AsyncSession, member: ActiveMember, schedule_id: uuid.UUID) -> None:
    row = await _get(db, member, schedule_id)
    await db.delete(row)
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="report.export_schedule_deleted",
        target=str(schedule_id),
    )
    await db.commit()


# --- Cron ----------------------------------------------------------------------------------------


async def start_due(db: AsyncSession, now: datetime | None = None) -> list[uuid.UUID]:
    """Cron: one export per due schedule; returns the exports to write."""
    at = now or now_utc()
    rows = list(
        await db.scalars(
            select(ReportExportSchedule)
            .where(ReportExportSchedule.active, ReportExportSchedule.next_run_at <= at)
            .order_by(ReportExportSchedule.next_run_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    started: list[uuid.UUID] = []
    for s in rows:
        tz = await _tz(db, s.workspace_id)
        s.next_run_at = next_run(s.frequency, s.weekday, s.hour, tz, at)
        s.last_run_at = at
        try:
            await forms.get_form(db, s.workspace_id, s.form_id)
        except Exception:  # the structure is gone: the schedule stops
            s.active = False
            continue
        first, last = run_range(s.frequency, at, tz)
        since = datetime.combine(first, time(0), tz)
        until = datetime.combine(last + timedelta(days=1), time(0), tz)
        params: dict[str, Any] = {
            "format": s.format,
            "range": {"type": "custom", "from": first.isoformat(), "to": last.isoformat()},
            "form_id": str(s.form_id),
            "region_ids": [],
            "conditions": [],
            "include": {"map": False, "photos": False, "gps": True},
            "anonymize_farmers": bool(s.options.get("anonymize_farmers")),
            "columns": s.options.get("columns", []),
            "since": since.isoformat(),
            "until": until.isoformat(),
            "schedule_id": str(s.id),
            "recipient_user_ids": list(s.recipient_user_ids),
        }
        export = ReportExport(
            workspace_id=s.workspace_id,
            requested_by_user_id=s.created_by_user_id,
            params=params,
            status="queued",
        )
        db.add(export)
        await db.flush()
        s.last_export_id = export.id
        started.append(export.id)
    await db.commit()
    return started


async def announce(db: AsyncSession, export: ReportExport) -> None:
    """After a scheduled export is written (or failed): email its recipients."""
    p = export.params
    if not p.get("schedule_id"):
        return
    emails = await _recipients(db, export.workspace_id, p.get("recipient_user_ids", []))
    if not emails:
        return
    name = await _form_name(db, export.workspace_id, uuid.UUID(p["form_id"]))
    span = (
        p["range"]["from"]
        if p["range"]["from"] == p["range"]["to"]
        else (f"{p['range']['from']} s.d. {p['range']['to']}")
    )
    if export.status == "done":
        email = mail.Email(
            subject=f"Laporan terjadwal: {name}",
            paragraphs=[
                f"Berkas {name} untuk {span} sudah siap ({export.row_count or 0} laporan).",
                "Masuk ke Fluctuz untuk mengunduhnya. Berkas tersimpan 7 hari.",
            ],
            button_label="Unduh berkas",
            button_url=f"{settings.app_base_url.rstrip('/')}/app/reports/exports/{export.id}",
        )
    else:
        email = mail.Email(
            subject=f"Laporan terjadwal gagal: {name}",
            paragraphs=[
                f"Berkas {name} untuk {span} gagal dibuat: {export.error or 'coba lagi nanti'}.",
            ],
        )
    for to in emails.values():
        await mail.send(to, email)
