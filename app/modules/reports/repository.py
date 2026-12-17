import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ColumnElement,
    Float,
    Select,
    and_,
    case,
    cast,
    delete,
    func,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

# Read-only joins for the names shown next to a report.
from app.modules.auth.models import User
from app.modules.extension_workers.models import ExtensionWorker
from app.modules.forms.models import Form
from app.modules.reference_data.models import ReferenceData
from app.modules.reports.models import (
    Report,
    ReportApproval,
    ReportAssignment,
    ReportCodeCounter,
    ReportCorrection,
    ReportExport,
    ReportPhoto,
    ReportValue,
)
from app.modules.subjects.models import Subject
from app.modules.workspaces.models import Workspace


async def get_timezone(db: AsyncSession, workspace_id: uuid.UUID) -> ZoneInfo:
    name = await db.scalar(select(Workspace.timezone).where(Workspace.id == workspace_id))
    return ZoneInfo(name or "Asia/Jakarta")


async def take_code_number(db: AsyncSession, workspace_id: uuid.UUID, period: str) -> int:
    """The next number for this workspace and month, atomically (row lock on the counter)."""
    result = await db.execute(
        insert(ReportCodeCounter)
        .values(workspace_id=workspace_id, period=period, last_value=1)
        .on_conflict_do_update(
            index_elements=["workspace_id", "period"],
            set_={"last_value": ReportCodeCounter.last_value + 1},
        )
        .returning(ReportCodeCounter.last_value)
    )
    return int(result.scalar_one())


async def get_report(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> Report | None:
    return await db.scalar(
        select(Report).where(Report.workspace_id == workspace_id, Report.id == report_id)
    )


@dataclass(frozen=True)
class ReportRow:
    """A report with the names a list shows next to it."""

    report: Report
    worker_name: str
    telegram_user_id: str | None
    form_name: str
    region_name: str | None
    photo_count: int
    subject_kind: str | None = None
    subject_code: str | None = None
    subject_name: str | None = None


def _rows_query() -> Select[Report, str, str | None, str, str, int, str, str, str]:
    photos = (
        select(func.count(ReportPhoto.id))
        .where(ReportPhoto.report_id == Report.id)
        .correlate(Report)
        .scalar_subquery()
    )
    region = aliased(ReferenceData)
    return (
        select(
            Report,
            ExtensionWorker.name,
            ExtensionWorker.telegram_user_id,
            Form.name,
            region.value,
            photos,
            Subject.kind,
            Subject.code,
            Subject.name,
        )
        .join(ExtensionWorker, ExtensionWorker.id == Report.extension_worker_id)
        .join(Form, Form.id == Report.form_id)
        .outerjoin(region, region.id == Report.region_id)
        .outerjoin(Subject, Subject.id == Report.subject_id)
    )


def _matches(q: str) -> ColumnElement[bool]:
    """Code, extension worker or region name contains `q` (case-insensitive, `%`/`_` literal)."""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    regions = select(ReferenceData.id).where(ReferenceData.value.ilike(pattern, escape="\\"))
    return or_(
        Report.code.ilike(pattern, escape="\\"),
        ExtensionWorker.name.ilike(pattern, escape="\\"),
        Report.region_id.in_(regions),
    )


def _row(values: Any) -> ReportRow:
    return ReportRow(*values)


async def list_reports(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    form_id: uuid.UUID | None,
    extension_worker_id: uuid.UUID | None,
    region_id: uuid.UUID | None,
    conditions: list[str] | None,
    needs_review: bool | None,
    verified: bool | None,
    voice: bool | None,
    since: datetime | None,
    until: datetime | None,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
    q: str | None = None,
    review_statuses: list[str] | None = None,
    subject_id: uuid.UUID | None = None,
) -> list[ReportRow]:
    """Newest first. One extra row tells the caller there is a next page; `after` is the
    (received_at, id) of the previous page's last row."""
    stmt = _rows_query().where(Report.workspace_id == workspace_id)
    if form_id is not None:
        stmt = stmt.where(Report.form_id == form_id)
    if extension_worker_id is not None:
        stmt = stmt.where(Report.extension_worker_id == extension_worker_id)
    if region_id is not None:
        stmt = stmt.where(Report.region_id == region_id)
    if subject_id is not None:
        stmt = stmt.where(Report.subject_id == subject_id)
    if conditions:
        known = [c for c in conditions if c != "unknown"]
        clauses = [Report.condition.in_(known)] if known else []
        if "unknown" in conditions:
            clauses.append(Report.condition.is_(None))
        stmt = stmt.where(or_(*clauses))
    if needs_review is not None:
        stmt = stmt.where(Report.needs_review.is_(needs_review))
    if review_statuses:
        stmt = stmt.where(Report.review_status.in_(review_statuses))
    if verified is not None:
        is_verified = Report.verified_at.is_not(None)
        stmt = stmt.where(is_verified if verified else ~is_verified)
    if voice is not None:
        is_voice = _is_voice()
        stmt = stmt.where(is_voice if voice else ~is_voice)
    if since is not None:
        stmt = stmt.where(Report.received_at >= since)
    if until is not None:
        stmt = stmt.where(Report.received_at < until)
    if q:
        stmt = stmt.where(_matches(q))
    if after is not None:
        at, last_id = after
        stmt = stmt.where(
            or_(Report.received_at < at, and_(Report.received_at == at, Report.id < last_id))
        )
    stmt = stmt.order_by(Report.received_at.desc(), Report.id.desc()).limit(limit + 1)
    return [_row(r) for r in (await db.execute(stmt)).all()]


async def get_report_row(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> ReportRow | None:
    stmt = _rows_query().where(Report.workspace_id == workspace_id, Report.id == report_id)
    values = (await db.execute(stmt)).one_or_none()
    return _row(values) if values is not None else None


async def list_photos(db: AsyncSession, report_id: uuid.UUID) -> list[ReportPhoto]:
    rows = await db.scalars(
        select(ReportPhoto)
        .where(ReportPhoto.report_id == report_id)
        .order_by(ReportPhoto.field_key, ReportPhoto.position)
    )
    return list(rows)


async def get_report_for_update(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> Report | None:
    return await db.scalar(
        select(Report)
        .where(Report.workspace_id == workspace_id, Report.id == report_id)
        .with_for_update()
    )


async def delete_values(db: AsyncSession, report_id: uuid.UUID) -> None:
    await db.execute(delete(ReportValue).where(ReportValue.report_id == report_id))


async def list_corrections(db: AsyncSession, report_id: uuid.UUID) -> list[ReportCorrection]:
    rows = await db.scalars(
        select(ReportCorrection)
        .where(ReportCorrection.report_id == report_id)
        .order_by(ReportCorrection.created_at)
    )
    return list(rows)


async def user_names(db: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = await db.execute(select(User.id, User.name).where(User.id.in_(user_ids)))
    return {uid: name for uid, name in rows.all()}


async def photo_reports(
    db: AsyncSession, photo_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    """The report (id, code) of each of these photos."""
    if not photo_ids:
        return {}
    rows = await db.execute(
        select(ReportPhoto.id, Report.id, Report.code)
        .join(Report, Report.id == ReportPhoto.report_id)
        .where(ReportPhoto.id.in_(photo_ids))
    )
    return {photo_id: (report_id, code) for photo_id, report_id, code in rows}


async def list_photos_received_before(
    db: AsyncSession, workspace_id: uuid.UUID, before: datetime, limit: int
) -> list[tuple[uuid.UUID, str]]:
    rows = await db.execute(
        select(ReportPhoto.id, ReportPhoto.object_key)
        .join(Report, Report.id == ReportPhoto.report_id)
        .where(Report.workspace_id == workspace_id, Report.received_at < before)
        .limit(limit)
    )
    return [(r[0], r[1]) for r in rows.all()]


async def delete_photos(db: AsyncSession, photo_ids: list[uuid.UUID]) -> None:
    await db.execute(delete(ReportPhoto).where(ReportPhoto.id.in_(photo_ids)))


async def photo_keys_in_use(db: AsyncSession, keys: list[str]) -> set[str]:
    rows = await db.scalars(select(ReportPhoto.object_key).where(ReportPhoto.object_key.in_(keys)))
    return set(rows)


# --- Voice Lab summary (roadmap 12.4) -----------------------------------------------------------


def _is_voice() -> ColumnElement[bool]:
    # A JSON object, not SQL NULL nor a JSON null left by an older write.
    return func.coalesce(func.jsonb_typeof(Report.voice), "null") == "object"


@dataclass(frozen=True)
class VoiceCounts:
    total: int
    pending: int
    today: int
    yesterday: int
    today_telegram: int
    this_month: int
    last_month: int


async def voice_counts(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    extension_worker_id: uuid.UUID | None,
    *,
    today: datetime,
    yesterday: datetime,
    month: datetime,
    last_month: datetime,
) -> VoiceCounts:
    """Voice reports counted in one pass; each bound is the start of a period."""
    at = Report.received_at
    on_telegram = ExtensionWorker.telegram_user_id.is_not(None)
    stmt = (
        select(
            func.count(),
            # Waiting for a supervisor: neither verified nor rejected (5.3).
            func.count().filter(Report.verified_at.is_(None), Report.review_status != "rejected"),
            func.count().filter(at >= today),
            func.count().filter(at >= yesterday, at < today),
            func.count().filter(at >= today, on_telegram),
            func.count().filter(at >= month),
            func.count().filter(at >= last_month, at < month),
        )
        .select_from(Report)
        .join(ExtensionWorker, ExtensionWorker.id == Report.extension_worker_id)
        .where(Report.workspace_id == workspace_id, _is_voice())
    )
    if extension_worker_id is not None:
        stmt = stmt.where(Report.extension_worker_id == extension_worker_id)
    return VoiceCounts(*(await db.execute(stmt)).one())


async def voice_confidence(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    extension_worker_id: uuid.UUID | None,
    since: datetime,
) -> float | None:
    """Mean of every per-field confidence stored with voice reports received since `since`."""
    raw = Report.voice["confidence"]
    obj = case((func.jsonb_typeof(raw) == "object", raw), else_=cast("{}", JSONB))
    each = func.jsonb_each_text(obj).table_valued("key", "value").render_derived()
    stmt = (
        select(func.avg(cast(each.c.value, Float)))
        .select_from(Report)
        .join(each, true())
        .where(Report.workspace_id == workspace_id, _is_voice(), Report.received_at >= since)
    )
    if extension_worker_id is not None:
        stmt = stmt.where(Report.extension_worker_id == extension_worker_id)
    value = await db.scalar(stmt)
    return float(value) if value is not None else None


@dataclass(frozen=True)
class VoiceCorrections:
    reports: int
    corrected: int
    # (form_version_id, field_key) corrected most often, or None.
    top: tuple[uuid.UUID, str] | None


async def voice_corrections(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    extension_worker_id: uuid.UUID | None,
    since: datetime,
) -> VoiceCorrections:
    scope = [Report.workspace_id == workspace_id, _is_voice(), Report.received_at >= since]
    if extension_worker_id is not None:
        scope.append(Report.extension_worker_id == extension_worker_id)
    corrected = (
        select(ReportCorrection.id)
        .where(ReportCorrection.report_id == Report.id)
        .correlate(Report)
        .exists()
    )
    reports, with_fix = (
        await db.execute(select(func.count(), func.count().filter(corrected)).where(*scope))
    ).one()
    top = (
        await db.execute(
            select(Report.form_version_id, ReportCorrection.field_key)
            .join(Report, Report.id == ReportCorrection.report_id)
            .where(*scope)
            .group_by(Report.form_version_id, ReportCorrection.field_key)
            .order_by(func.count().desc(), ReportCorrection.field_key)
            .limit(1)
        )
    ).one_or_none()
    return VoiceCorrections(int(reports), int(with_fix), (top[0], top[1]) if top else None)


# --- Report downloads (roadmap 5.4) -------------------------------------------------------------


@dataclass(frozen=True)
class ReportFilter:
    """What a download (and its count) covers; `until` is exclusive."""

    since: datetime
    until: datetime
    form_id: uuid.UUID | None = None
    region_ids: tuple[uuid.UUID, ...] = ()
    conditions: tuple[str, ...] = ()


def _filter_clauses(workspace_id: uuid.UUID, f: ReportFilter) -> list[ColumnElement[bool]]:
    clauses = [
        Report.workspace_id == workspace_id,
        Report.received_at >= f.since,
        Report.received_at < f.until,
    ]
    if f.form_id is not None:
        clauses.append(Report.form_id == f.form_id)
    if f.region_ids:
        # A report keeps its most specific region: a regency also covers its districts.
        children = select(ReferenceData.id).where(ReferenceData.parent_id.in_(f.region_ids))
        clauses.append(or_(Report.region_id.in_(f.region_ids), Report.region_id.in_(children)))
    if f.conditions:
        known = [c for c in f.conditions if c != "unknown"]
        either = [Report.condition.in_(known)] if known else []
        if "unknown" in f.conditions:
            either.append(Report.condition.is_(None))
        clauses.append(or_(*either))
    return clauses


async def count_reports(db: AsyncSession, workspace_id: uuid.UUID, f: ReportFilter) -> int:
    stmt = select(func.count()).select_from(Report).where(*_filter_clauses(workspace_id, f))
    return int(await db.scalar(stmt) or 0)


async def export_rows(
    db: AsyncSession, workspace_id: uuid.UUID, f: ReportFilter, limit: int
) -> list[ReportRow]:
    """Oldest first, at most `limit` + 1 rows so the caller can tell there were more."""
    stmt = (
        _rows_query()
        .where(*_filter_clauses(workspace_id, f))
        .order_by(Report.received_at, Report.id)
        .limit(limit + 1)
    )
    return [_row(r) for r in (await db.execute(stmt)).all()]


async def count_open_exports(db: AsyncSession, workspace_id: uuid.UUID) -> int:
    stmt = select(func.count()).where(
        ReportExport.workspace_id == workspace_id,
        ReportExport.status.in_(("queued", "running")),
    )
    return int(await db.scalar(stmt) or 0)


async def get_export(
    db: AsyncSession, workspace_id: uuid.UUID, export_id: uuid.UUID
) -> ReportExport | None:
    return await db.scalar(
        select(ReportExport)
        .where(ReportExport.workspace_id == workspace_id, ReportExport.id == export_id)
        # A job may have changed it in another session since this one loaded it.
        .execution_options(populate_existing=True)
    )


async def claim_export(db: AsyncSession, export_id: uuid.UUID) -> ReportExport | None:
    """The queued export, locked; None once another run took it (a retried job does nothing)."""
    return await db.scalar(
        select(ReportExport)
        .where(ReportExport.id == export_id, ReportExport.status == "queued")
        .with_for_update(skip_locked=True)
    )


async def list_expired_exports(db: AsyncSession, now: datetime, limit: int) -> list[ReportExport]:
    rows = await db.scalars(
        select(ReportExport)
        .where(ReportExport.status == "done", ReportExport.expires_at < now)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(rows)


# --- Review queue (roadmap 5.3) ------------------------------------------------------------------


def _window(
    workspace_id: uuid.UUID,
    form_id: uuid.UUID | None,
    since: datetime | None,
    until: datetime | None,
    extension_worker_id: uuid.UUID | None = None,
) -> list[ColumnElement[bool]]:
    scope = [Report.workspace_id == workspace_id]
    if form_id is not None:
        scope.append(Report.form_id == form_id)
    if extension_worker_id is not None:
        scope.append(Report.extension_worker_id == extension_worker_id)
    if since is not None:
        scope.append(Report.received_at >= since)
    if until is not None:
        scope.append(Report.received_at < until)
    return scope


async def count_per_review_status(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    form_id: uuid.UUID | None,
    extension_worker_id: uuid.UUID | None,
    since: datetime | None,
    until: datetime | None,
) -> dict[str, int]:
    rows = await db.execute(
        select(Report.review_status, func.count())
        .where(*_window(workspace_id, form_id, since, until, extension_worker_id))
        .group_by(Report.review_status)
    )
    return {status: int(n) for status, n in rows.all()}


async def approve_passing(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    at: datetime,
    *,
    form_id: uuid.UUID | None,
    extension_worker_id: uuid.UUID | None,
    since: datetime | None,
    until: datetime | None,
) -> list[str]:
    """Every `auto_approved` report in the window becomes `approved`; returns their codes."""
    result = await db.execute(
        update(Report)
        .where(
            *_window(workspace_id, form_id, since, until, extension_worker_id),
            Report.review_status == "auto_approved",
        )
        .values(review_status="approved", verified_at=at, verified_by_user_id=user_id)
        .returning(Report.code)
    )
    return list(result.scalars())


async def form_settings(db: AsyncSession, form_id: uuid.UUID) -> dict[str, Any]:
    return (await db.scalar(select(Form.settings).where(Form.id == form_id))) or {}


async def list_approvals(db: AsyncSession, report_id: uuid.UUID) -> list[ReportApproval]:
    rows = await db.scalars(
        select(ReportApproval)
        .where(ReportApproval.report_id == report_id)
        .order_by(ReportApproval.step_index)
    )
    return list(rows)


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)


async def get_assignment(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID, *, for_update: bool = False
) -> ReportAssignment | None:
    query = select(ReportAssignment).where(
        ReportAssignment.workspace_id == workspace_id, ReportAssignment.report_id == report_id
    )
    if for_update:
        query = query.with_for_update()
    return await db.scalar(query)


async def last_answers(
    db: AsyncSession, workspace_id: uuid.UUID, worker_id: uuid.UUID, form_id: uuid.UUID
) -> dict[str, Any]:
    """Answers of the worker's latest report on a structure; {} when there is none."""
    answers = await db.scalar(
        select(Report.answers)
        .where(
            Report.workspace_id == workspace_id,
            Report.extension_worker_id == worker_id,
            Report.form_id == form_id,
        )
        .order_by(Report.received_at.desc())
        .limit(1)
    )
    return dict(answers or {})


@dataclass(frozen=True)
class WorkerProgress:
    week: int
    today: int
    waiting: int


async def worker_progress(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    worker_id: uuid.UUID,
    week_start: datetime,
    day_start: datetime,
) -> WorkerProgress:
    """A worker's own reports since `week_start` (rejected ones left out): how many, how many
    since `day_start`, and how many still wait for a reviewer."""
    row = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(Report.received_at >= day_start),
                func.count().filter(Report.review_status == "needs_review"),
            ).where(
                Report.workspace_id == workspace_id,
                Report.extension_worker_id == worker_id,
                Report.received_at >= week_start,
                Report.review_status != "rejected",
            )
        )
    ).one()
    return WorkerProgress(week=row[0], today=row[1], waiting=row[2])
