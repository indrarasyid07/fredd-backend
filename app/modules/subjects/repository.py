import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, literal_column, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.subjects.models import Subject

# (subject, report count, last report time); reports are counted by SQL so the subjects module
# never imports the reports one (reports depend on subjects, not the other way).
Row = tuple[Subject, int, datetime | None]

_REPORTS = "from reports r where r.subject_id = subjects.id and r.review_status <> 'rejected'"
_COUNT = literal_column(f"(select count(*) {_REPORTS})").label("report_count")
_LAST = literal_column(f"(select max(r.received_at) {_REPORTS})").label("last_report_at")


async def find(db: AsyncSession, workspace_id: uuid.UUID, kind: str, said: str) -> Subject | None:
    """By code, then by name, ignoring case."""
    low = said.lower()
    rows = await db.scalars(
        select(Subject)
        .where(
            Subject.workspace_id == workspace_id,
            Subject.kind == kind,
            or_(func.lower(Subject.code) == low, func.lower(Subject.name) == low),
        )
        .order_by((func.lower(Subject.code) == low).desc(), Subject.created_at)
        .limit(1)
    )
    return rows.first()


async def code_taken(
    db: AsyncSession, workspace_id: uuid.UUID, kind: str, code: str, but: uuid.UUID | None = None
) -> bool:
    stmt = select(Subject.id).where(
        Subject.workspace_id == workspace_id,
        Subject.kind == kind,
        func.lower(Subject.code) == code.lower(),
    )
    if but is not None:
        stmt = stmt.where(Subject.id != but)
    return (await db.scalar(stmt)) is not None


async def get(db: AsyncSession, workspace_id: uuid.UUID, subject_id: uuid.UUID) -> Row | None:
    row = (
        await db.execute(
            select(Subject, _COUNT, _LAST).where(
                Subject.workspace_id == workspace_id, Subject.id == subject_id
            )
        )
    ).first()
    return (row[0], int(row[1]), row[2]) if row else None


async def list_subjects(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    kind: str | None,
    query: str | None,
    status: str | None,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[Row]:
    """Most recently changed first; cursor (updated_at, id)."""
    stmt = select(Subject, _COUNT, _LAST).where(Subject.workspace_id == workspace_id)
    if kind:
        stmt = stmt.where(Subject.kind == kind)
    if status:
        stmt = stmt.where(Subject.status == status)
    if query:
        like = f"%{query.lower()}%"
        stmt = stmt.where(
            or_(func.lower(Subject.code).like(like), func.lower(Subject.name).like(like))
        )
    if after is not None:
        stmt = stmt.where(tuple_(Subject.updated_at, Subject.id) < after)
    rows = await db.execute(
        stmt.order_by(Subject.updated_at.desc(), Subject.id.desc()).limit(limit + 1)
    )
    return [(s, int(n), last) for s, n, last in rows.all()]


async def kinds(db: AsyncSession, workspace_id: uuid.UUID) -> list[tuple[str, int]]:
    rows = await db.execute(
        select(Subject.kind, func.count())
        .where(Subject.workspace_id == workspace_id, Subject.status == "active")
        .group_by(Subject.kind)
        .order_by(Subject.kind)
    )
    return [(k, int(n)) for k, n in rows.all()]


def add(db: AsyncSession, **values: Any) -> Subject:
    subject = Subject(**values)
    db.add(subject)
    return subject
