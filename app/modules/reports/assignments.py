"""The follow-up officer of a report (roadmap 5.6, D15): assign a workspace member with a note,
remind them, reassign, and mark the report handled. Each step is audited; the officer gets an
email (queued, never raises)."""

import uuid
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.time import now_utc
from app.modules.audit import service as audit
from app.modules.members import service as members
from app.modules.reports import assignment_emails as emails
from app.modules.reports import repository
from app.modules.reports.errors import (
    AssigneeNotMember,
    AssignmentMissing,
    AssignmentResolved,
    ReminderTooSoon,
    ReportNotFound,
)
from app.modules.reports.models import Report, ReportAssignment
from app.modules.reports.schemas import AssigneeOut, AssignmentOut, AssignRequest

REMIND_EVERY = timedelta(hours=1)


async def assignees(db: AsyncSession, workspace_id: uuid.UUID) -> list[AssigneeOut]:
    people = await members.active_people(db, workspace_id)
    return [AssigneeOut(user_id=p.user_id, name=p.name, role=p.role) for p in people]


async def _report(db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID) -> Report:
    report = await repository.get_report(db, workspace_id, report_id)
    if report is None:
        raise ReportNotFound()
    return report


async def _out(db: AsyncSession, a: ReportAssignment) -> AssignmentOut:
    person = (
        await members.active_person(db, a.workspace_id, a.assignee_user_id)
        if a.assignee_user_id
        else None
    )
    ids = {i for i in (a.assigned_by_user_id, a.resolved_by_user_id) if i}
    names = await repository.user_names(db, ids)
    return AssignmentOut(
        status=a.status,  # pyright: ignore[reportArgumentType]  # CHECK constraint
        assignee=AssigneeOut(user_id=person.user_id, name=person.name, role=person.role)
        if person
        else None,
        note=a.note,
        assigned_by=names.get(a.assigned_by_user_id) if a.assigned_by_user_id else None,
        assigned_at=a.assigned_at,
        reminded_at=a.reminded_at,
        reminders=a.reminders,
        resolved_at=a.resolved_at,
        resolved_by=names.get(a.resolved_by_user_id) if a.resolved_by_user_id else None,
    )


async def get_assignment(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> AssignmentOut | None:
    await _report(db, workspace_id, report_id)
    a = await repository.get_assignment(db, workspace_id, report_id)
    return await _out(db, a) if a else None


async def assign(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    report_id: uuid.UUID,
    body: AssignRequest,
) -> AssignmentOut:
    """Assign, or reassign (also after "handled": that reopens the follow-up)."""
    report = await _report(db, workspace_id, report_id)
    person = await members.active_person(db, workspace_id, body.assignee_user_id)
    if person is None:
        raise AssigneeNotMember()
    note = (body.note or "").strip() or None
    a = await repository.get_assignment(db, workspace_id, report_id, for_update=True)
    action = "report.assign" if a is None else "report.reassign"
    now = now_utc()
    if a is None:
        a = ReportAssignment(workspace_id=workspace_id, report_id=report.id, reminders=0)
        db.add(a)
    a.assignee_user_id = person.user_id
    a.assigned_by_user_id = actor_id
    a.note = note
    a.status = "assigned"
    a.assigned_at = now
    a.reminded_at = None
    a.reminders = 0
    a.resolved_at = None
    a.resolved_by_user_id = None
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action=action,
        target=str(report.id),
        details={"code": report.code, "assignee": person.name},
    )
    await db.commit()
    await db.refresh(a)
    by = (await repository.user_names(db, {actor_id})).get(actor_id, "Administrator")
    email = emails.assigned(report_id=str(report.id), code=report.code, by=by, note=note)
    await mail.send(person.email, email)
    return await _out(db, a)


async def _open(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> ReportAssignment:
    a = await repository.get_assignment(db, workspace_id, report_id, for_update=True)
    if a is None:
        raise AssignmentMissing()
    if a.status == "resolved":
        raise AssignmentResolved()
    return a


async def remind(
    db: AsyncSession, workspace_id: uuid.UUID, actor_id: uuid.UUID, report_id: uuid.UUID
) -> AssignmentOut:
    """Email the officer again; at most once an hour."""
    report = await _report(db, workspace_id, report_id)
    a = await _open(db, workspace_id, report_id)
    now = now_utc()
    if a.reminded_at is not None and now - a.reminded_at < REMIND_EVERY:
        raise ReminderTooSoon()
    person = (
        await members.active_person(db, workspace_id, a.assignee_user_id)
        if a.assignee_user_id
        else None
    )
    if person is None:
        raise AssigneeNotMember()  # the officer left: reassign instead
    a.reminded_at = now
    a.reminders += 1
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action="report.remind",
        target=str(report.id),
        details={"code": report.code, "assignee": person.name},
    )
    await db.commit()
    await db.refresh(a)
    by = (await repository.user_names(db, {actor_id})).get(actor_id, "Administrator")
    await mail.send(
        person.email, emails.reminder(report_id=str(report.id), code=report.code, by=by)
    )
    return await _out(db, a)


async def resolve(
    db: AsyncSession, workspace_id: uuid.UUID, actor_id: uuid.UUID, report_id: uuid.UUID
) -> AssignmentOut:
    """ "Tandai ditangani". The officer or any reviewer and up may do it."""
    report = await _report(db, workspace_id, report_id)
    a = await _open(db, workspace_id, report_id)
    a.status = "resolved"
    a.resolved_at = now_utc()
    a.resolved_by_user_id = actor_id
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action="report.resolve",
        target=str(report.id),
        details={"code": report.code},
    )
    await db.commit()
    await db.refresh(a)
    return await _out(db, a)
