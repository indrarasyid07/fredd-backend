"""Subjects (fitur umum Fase 2, K3). A report names its subject in the structure's subject field
(role "subject", `subject_kind`); `resolve` finds it by code or name, ignoring case, or makes it.
People manage subjects on the dashboard: list per kind, edit name, code and attributes, archive."""

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import InvalidCursor
from app.modules.audit import service as audit
from app.modules.subjects import repository
from app.modules.subjects.errors import SubjectCodeTaken, SubjectNotFound
from app.modules.subjects.models import Subject
from app.modules.subjects.schemas import (
    CreateSubjectRequest,
    SubjectKindOut,
    SubjectOut,
    UpdateSubjectRequest,
)
from app.modules.workspaces.service import ActiveMember

Key = tuple[datetime, uuid.UUID]


def clean(said: str) -> str:
    """What was typed or said, as a code: single spaces, at most 60 characters."""
    return " ".join(said.split())[:60]


def kind_label(kind: str) -> str:
    return kind.replace("_", " ").capitalize()


async def resolve(
    db: AsyncSession, workspace_id: uuid.UUID, kind: str, said: str
) -> Subject | None:
    """The subject a report names; a new one when nothing matches. Joins the caller's
    transaction. None for an empty answer."""
    code = clean(said)
    if not code:
        return None
    found = await repository.find(db, workspace_id, kind, code)
    if found is not None:
        return found
    subject = repository.add(db, workspace_id=workspace_id, kind=kind, code=code, name=code)
    await db.flush()
    return subject


def _out(row: repository.Row) -> SubjectOut:
    s, count, last = row
    return SubjectOut(
        id=s.id,
        kind=s.kind,
        code=s.code,
        name=s.name,
        status=s.status,  # type: ignore[arg-type]
        attributes=s.attributes or {},
        report_count=count,
        last_report_at=last,
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


def _key(after: list[str] | None) -> Key | None:
    if after is None:
        return None
    try:
        return datetime.fromisoformat(after[0]), uuid.UUID(after[1])
    except ValueError:
        raise InvalidCursor() from None


async def list_subjects(
    db: AsyncSession,
    member: ActiveMember,
    *,
    kind: str | None,
    query: str | None,
    status: str | None,
    after: list[str] | None,
    limit: int,
) -> tuple[list[SubjectOut], Key | None]:
    rows = await repository.list_subjects(
        db,
        member.workspace_id,
        kind=kind,
        query=query.strip() if query else None,
        status=status,
        after=_key(after),
        limit=limit,
    )
    page = rows[:limit]
    more = (page[-1][0].updated_at, page[-1][0].id) if len(rows) > limit else None
    return [_out(r) for r in page], more


async def kinds(db: AsyncSession, member: ActiveMember) -> list[SubjectKindOut]:
    return [
        SubjectKindOut(kind=k, label=kind_label(k), count=n)
        for k, n in await repository.kinds(db, member.workspace_id)
    ]


async def get_subject(db: AsyncSession, member: ActiveMember, subject_id: uuid.UUID) -> SubjectOut:
    row = await repository.get(db, member.workspace_id, subject_id)
    if row is None:
        raise SubjectNotFound()
    return _out(row)


async def create_subject(
    db: AsyncSession, member: ActiveMember, data: CreateSubjectRequest
) -> SubjectOut:
    code = clean(data.code)
    if await repository.code_taken(db, member.workspace_id, data.kind, code):
        raise SubjectCodeTaken(field="code")
    subject = repository.add(
        db,
        workspace_id=member.workspace_id,
        kind=data.kind,
        code=code,
        name=(data.name or code).strip(),
        attributes=dict(data.attributes),
    )
    await db.flush()
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="subject.created",
        target=str(subject.id),
        details={"kind": subject.kind, "code": subject.code},
    )
    await db.commit()
    return await get_subject(db, member, subject.id)


async def update_subject(
    db: AsyncSession, member: ActiveMember, subject_id: uuid.UUID, data: UpdateSubjectRequest
) -> SubjectOut:
    row = await repository.get(db, member.workspace_id, subject_id)
    if row is None:
        raise SubjectNotFound()
    subject = row[0]
    changed: dict[str, object] = {}
    if data.code is not None and clean(data.code) != subject.code:
        code = clean(data.code)
        if await repository.code_taken(db, member.workspace_id, subject.kind, code, but=subject.id):
            raise SubjectCodeTaken(field="code")
        changed["code"] = [subject.code, code]
        subject.code = code
    if data.name is not None and data.name != subject.name:
        changed["name"] = [subject.name, data.name]
        subject.name = data.name
    if data.status is not None and data.status != subject.status:
        changed["status"] = [subject.status, data.status]
        subject.status = data.status
    if data.attributes is not None and data.attributes != subject.attributes:
        changed["attributes"] = sorted(data.attributes)
        subject.attributes = dict(data.attributes)  # a new dict, so the JSONB change is saved
    if changed:
        await audit.record(
            db,
            workspace_id=member.workspace_id,
            actor_user_id=member.member.user_id,
            action="subject.updated",
            target=str(subject.id),
            details=changed,
        )
        await db.commit()
    return await get_subject(db, member, subject_id)
