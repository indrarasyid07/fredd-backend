import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import column, func, select, table, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.findings.models import OPEN_STATUSES, Finding, FindingCodeCounter

# Other modules' tables, read by name only (findings never import their models or services).
_reports = table("reports", column("id"), column("code"), column("workspace_id"))
_subjects = table("subjects", column("id"), column("name"), column("workspace_id"))
_owner = table("users", column("id"), column("name")).alias("owner")
_resolver = table("users", column("id"), column("name")).alias("resolver")
_creator = table("users", column("id"), column("name")).alias("creator")


@dataclass
class FindingRow:
    finding: Finding
    report_code: str | None
    subject_name: str | None
    owner_name: str | None
    resolver_name: str | None
    creator_name: str | None


def _query() -> Any:
    return (
        select(
            Finding,
            _reports.c.code,
            _subjects.c.name,
            _owner.c.name,
            _resolver.c.name,
            _creator.c.name,
        )
        .outerjoin(_reports, _reports.c.id == Finding.report_id)
        .outerjoin(_subjects, _subjects.c.id == Finding.subject_id)
        .outerjoin(_owner, _owner.c.id == Finding.owner_user_id)
        .outerjoin(_resolver, _resolver.c.id == Finding.resolved_by_user_id)
        .outerjoin(_creator, _creator.c.id == Finding.created_by_user_id)
    )


async def take_number(db: AsyncSession, workspace_id: uuid.UUID, period: str) -> int:
    result = await db.execute(
        insert(FindingCodeCounter)
        .values(workspace_id=workspace_id, period=period, last_value=1)
        .on_conflict_do_update(
            index_elements=["workspace_id", "period"],
            set_={"last_value": FindingCodeCounter.last_value + 1},
        )
        .returning(FindingCodeCounter.last_value)
    )
    return int(result.scalar_one())


async def get_row(
    db: AsyncSession, workspace_id: uuid.UUID, finding_id: uuid.UUID
) -> FindingRow | None:
    row = (
        await db.execute(
            _query().where(Finding.workspace_id == workspace_id, Finding.id == finding_id)
        )
    ).first()
    return FindingRow(*row) if row else None


async def get_for_update(
    db: AsyncSession, workspace_id: uuid.UUID, finding_id: uuid.UUID
) -> Finding | None:
    return await db.scalar(
        select(Finding)
        .where(Finding.workspace_id == workspace_id, Finding.id == finding_id)
        .with_for_update()
    )


async def list_rows(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    statuses: tuple[str, ...] | None,
    report_id: uuid.UUID | None,
    subject_id: uuid.UUID | None,
    owner_id: uuid.UUID | None,
    overdue_before: date | None,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[FindingRow]:
    """Newest first; cursor (created_at, id)."""
    stmt = _query().where(Finding.workspace_id == workspace_id)
    if statuses:
        stmt = stmt.where(Finding.status.in_(statuses))
    if report_id is not None:
        stmt = stmt.where(Finding.report_id == report_id)
    if subject_id is not None:
        stmt = stmt.where(Finding.subject_id == subject_id)
    if owner_id is not None:
        stmt = stmt.where(Finding.owner_user_id == owner_id)
    if overdue_before is not None:
        stmt = stmt.where(Finding.status.in_(OPEN_STATUSES), Finding.due_date < overdue_before)
    if after is not None:
        stmt = stmt.where(tuple_(Finding.created_at, Finding.id) < after)
    rows = await db.execute(
        stmt.order_by(Finding.created_at.desc(), Finding.id.desc()).limit(limit + 1)
    )
    return [FindingRow(*r) for r in rows.all()]


async def counts(
    db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, today: date
) -> tuple[int, int, int]:
    is_open = Finding.status.in_(OPEN_STATUSES)
    row = (
        await db.execute(
            select(
                func.count().filter(is_open),
                func.count().filter(is_open, Finding.due_date < today),
                func.count().filter(is_open, Finding.owner_user_id == user_id),
            ).where(Finding.workspace_id == workspace_id)
        )
    ).one()
    return int(row[0]), int(row[1]), int(row[2])


async def open_for_report(db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID) -> int:
    value = await db.scalar(
        select(func.count()).where(
            Finding.workspace_id == workspace_id,
            Finding.report_id == report_id,
            Finding.status.in_(OPEN_STATUSES),
        )
    )
    return int(value or 0)


async def in_workspace(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    report_id: uuid.UUID | None = None,
    subject_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> bool:
    """The linked report, subject or member belongs to this workspace."""
    if report_id is not None:
        q = text("select 1 from reports where id = :id and workspace_id = :ws")
        if (await db.scalar(q, {"id": report_id, "ws": workspace_id})) is None:
            return False
    if subject_id is not None:
        q = text("select 1 from subjects where id = :id and workspace_id = :ws")
        if (await db.scalar(q, {"id": subject_id, "ws": workspace_id})) is None:
            return False
    if user_id is not None:
        q = text(
            "select 1 from members where user_id = :id and workspace_id = :ws "
            "and approved_at is not null"
        )
        if (await db.scalar(q, {"id": user_id, "ws": workspace_id})) is None:
            return False
    return True


async def subject_of_report(db: AsyncSession, report_id: uuid.UUID) -> uuid.UUID | None:
    return await db.scalar(text("select subject_id from reports where id = :id"), {"id": report_id})
