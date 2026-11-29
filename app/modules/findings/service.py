"""Findings (fitur umum Fase 3, K5; B-XXX). Fluctuz opens one per value outside its
specification when a report is made; staff open others by hand. A finding is followed up by an
owner before a due date with actions (CAPA) and closed with a resolution. A report cannot be
verified while one of its findings is open."""

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import InvalidCursor
from app.core.time import now_utc
from app.modules.audit import service as audit
from app.modules.findings import repository
from app.modules.findings.errors import FindingNotFound, InvalidFindingLink, ResolutionRequired
from app.modules.findings.models import OPEN_STATUSES, Finding
from app.modules.findings.schemas import (
    CreateFindingRequest,
    FindingAction,
    FindingBrief,
    FindingOut,
    FindingSummaryOut,
    RefOut,
    UpdateFindingRequest,
)
from app.modules.webhooks import delivery as webhooks
from app.modules.workspaces import service as workspaces
from app.modules.workspaces.service import ActiveMember

Key = tuple[datetime, uuid.UUID]
STATUS_GROUPS = {"open": OPEN_STATUSES, "done": ("resolved", "cancelled")}


async def _today(db: AsyncSession, workspace_id: uuid.UUID) -> date:
    tz = ZoneInfo(await workspaces.get_timezone_name(db, workspace_id))
    return now_utc().astimezone(tz).date()


async def _new(db: AsyncSession, workspace_id: uuid.UUID, **values: object) -> Finding:
    tz = ZoneInfo(await workspaces.get_timezone_name(db, workspace_id))
    period = now_utc().astimezone(tz).strftime("%y%m")
    number = await repository.take_number(db, workspace_id, period)
    finding = Finding(workspace_id=workspace_id, code=f"TM-{period}-{number:04d}", **values)
    db.add(finding)
    await db.flush()
    ids = ("report_id", "subject_id", "form_id", "extension_worker_id")
    await webhooks.record(
        db,
        workspace_id,
        "finding.opened",
        {
            "finding": {
                "id": str(finding.id),
                "code": finding.code,
                "title": finding.title,
                "severity": finding.severity,
                "source": finding.source,
                **{k: str(getattr(finding, k)) if getattr(finding, k) else None for k in ids},
            }
        },
    )
    return finding


async def open_out_of_spec(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    report_id: uuid.UUID,
    subject_id: uuid.UUID | None,
    items: list[tuple[str, str]],
) -> None:
    """One finding per (field key, title) of a new report's values outside their limits.
    Joins the caller's transaction."""
    for key, title in items:
        await _new(
            db,
            workspace_id,
            source="out_of_spec",
            report_id=report_id,
            subject_id=subject_id,
            field_key=key,
            title=title[:200],
            severity="major",
        )


async def open_missed(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    form_id: uuid.UUID,
    extension_worker_id: uuid.UUID | None,
    subject_id: uuid.UUID | None,
    title: str,
    detail: str,
) -> None:
    """A check that did not happen in time (checks.py). Joins the caller's transaction."""
    await _new(
        db,
        workspace_id,
        source="missed_check",
        form_id=form_id,
        extension_worker_id=extension_worker_id,
        subject_id=subject_id,
        title=title[:200],
        detail=detail,
        severity="major",
    )


async def open_count_for_report(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> int:
    return await repository.open_for_report(db, workspace_id, report_id)


async def briefs_for_report(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> list[FindingBrief]:
    rows = await repository.list_rows(
        db, workspace_id, statuses=None, report_id=report_id, subject_id=None, owner_id=None,
        overdue_before=None, after=None, limit=50,
    )  # fmt: skip
    return [
        FindingBrief(
            id=r.finding.id,
            code=r.finding.code,
            title=r.finding.title,
            severity=r.finding.severity,  # type: ignore[arg-type]
            status=r.finding.status,  # type: ignore[arg-type]
        )
        for r in rows
    ]


def _ref(id_: uuid.UUID | None, label: str | None) -> RefOut | None:
    return RefOut(id=id_, label=label or "") if id_ is not None and label is not None else None


def _out(row: repository.FindingRow, today: date) -> FindingOut:
    f = row.finding
    return FindingOut(
        id=f.id,
        code=f.code,
        title=f.title,
        severity=f.severity,  # type: ignore[arg-type]
        status=f.status,  # type: ignore[arg-type]
        source=f.source,  # type: ignore[arg-type]
        field_key=f.field_key,
        detail=f.detail,
        category=f.category,
        report=_ref(f.report_id, row.report_code),
        subject=_ref(f.subject_id, row.subject_name),
        owner=_ref(f.owner_user_id, row.owner_name),
        due_date=f.due_date,
        overdue=f.status in OPEN_STATUSES and f.due_date is not None and f.due_date < today,
        actions=[FindingAction.model_validate(a) for a in f.actions or []],
        resolution=f.resolution,
        resolved_at=f.resolved_at,
        resolved_by=_ref(f.resolved_by_user_id, row.resolver_name),
        created_by=_ref(f.created_by_user_id, row.creator_name),
        created_at=f.created_at,
        updated_at=f.updated_at,
    )


def _key(after: list[str] | None) -> Key | None:
    if after is None:
        return None
    try:
        return datetime.fromisoformat(after[0]), uuid.UUID(after[1])
    except ValueError:
        raise InvalidCursor() from None


async def list_findings(
    db: AsyncSession,
    member: ActiveMember,
    *,
    status: str,
    report_id: uuid.UUID | None,
    subject_id: uuid.UUID | None,
    mine: bool,
    overdue: bool,
    after: list[str] | None,
    limit: int,
) -> tuple[list[FindingOut], Key | None]:
    today = await _today(db, member.workspace_id)
    rows = await repository.list_rows(
        db,
        member.workspace_id,
        statuses=STATUS_GROUPS.get(status),
        report_id=report_id,
        subject_id=subject_id,
        owner_id=member.member.user_id if mine else None,
        overdue_before=today if overdue else None,
        after=_key(after),
        limit=limit,
    )
    page = rows[:limit]
    more = (page[-1].finding.created_at, page[-1].finding.id) if len(rows) > limit else None
    return [_out(r, today) for r in page], more


async def summary(db: AsyncSession, member: ActiveMember) -> FindingSummaryOut:
    today = await _today(db, member.workspace_id)
    open_, overdue, mine = await repository.counts(
        db, member.workspace_id, member.member.user_id, today
    )
    return FindingSummaryOut(open=open_, overdue=overdue, mine=mine)


async def get_finding(db: AsyncSession, member: ActiveMember, finding_id: uuid.UUID) -> FindingOut:
    row = await repository.get_row(db, member.workspace_id, finding_id)
    if row is None:
        raise FindingNotFound()
    return _out(row, await _today(db, member.workspace_id))


async def create_finding(
    db: AsyncSession, member: ActiveMember, data: CreateFindingRequest
) -> FindingOut:
    ws = member.workspace_id
    if not await repository.in_workspace(
        db, ws, report_id=data.report_id, subject_id=data.subject_id, user_id=data.owner_user_id
    ):
        raise InvalidFindingLink()
    subject_id = data.subject_id
    if subject_id is None and data.report_id is not None:
        subject_id = await repository.subject_of_report(db, data.report_id)
    finding = await _new(
        db,
        ws,
        source="manual",
        report_id=data.report_id,
        subject_id=subject_id,
        title=data.title,
        detail=data.detail,
        severity=data.severity,
        category=data.category,
        owner_user_id=data.owner_user_id,
        due_date=data.due_date,
        actions=[a.model_dump() for a in data.actions],
        created_by_user_id=member.member.user_id,
    )
    await audit.record(
        db,
        workspace_id=ws,
        actor_user_id=member.member.user_id,
        action="finding.created",
        target=str(finding.id),
        details={
            "code": finding.code,
            "report_id": str(data.report_id) if data.report_id else None,
        },
    )
    await db.commit()
    return await get_finding(db, member, finding.id)


async def update_finding(
    db: AsyncSession, member: ActiveMember, finding_id: uuid.UUID, data: UpdateFindingRequest
) -> FindingOut:
    ws = member.workspace_id
    finding = await repository.get_for_update(db, ws, finding_id)
    if finding is None:
        raise FindingNotFound()
    sent = data.model_dump(exclude_unset=True)
    if "owner_user_id" in sent and sent["owner_user_id"] is not None:
        if not await repository.in_workspace(db, ws, user_id=sent["owner_user_id"]):
            raise InvalidFindingLink(field="owner_user_id")
    status = sent.get("status", finding.status)
    resolution = sent.get("resolution", finding.resolution)
    if status == "resolved" and not (resolution or "").strip():
        raise ResolutionRequired(field="resolution")
    changed: dict[str, object] = {}
    for name in (
        "title",
        "detail",
        "severity",
        "category",
        "owner_user_id",
        "due_date",
        "resolution",
    ):
        if name in sent and sent[name] != getattr(finding, name):
            changed[name] = str(sent[name]) if sent[name] is not None else None
            setattr(finding, name, sent[name])
    if "actions" in sent and sent["actions"] is not None:
        actions = [FindingAction.model_validate(a).model_dump() for a in sent["actions"]]
        if actions != finding.actions:
            changed["actions"] = len(actions)
            finding.actions = actions
    if status != finding.status:
        changed["status"] = [finding.status, status]
        finding.status = status
        closing = status in ("resolved", "cancelled")
        finding.resolved_at = now_utc() if closing else None
        finding.resolved_by_user_id = member.member.user_id if closing else None
    if changed:
        await audit.record(
            db,
            workspace_id=ws,
            actor_user_id=member.member.user_id,
            action="finding.updated",
            target=str(finding.id),
            details=changed,
        )
        await db.commit()
    return await get_finding(db, member, finding_id)
