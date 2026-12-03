import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.forms.models import (
    Form,
    FormTemplate,
    FormTemplateSector,
    FormVersion,
    Project,
)


async def get_form(db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID) -> Form | None:
    query = select(Form).where(Form.id == form_id, Form.workspace_id == workspace_id)
    return await db.scalar(query)


async def get_form_for_update(
    db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID
) -> Form | None:
    """Locks the row so two autosaves of the same form apply one after the other."""
    query = (
        select(Form).where(Form.id == form_id, Form.workspace_id == workspace_id).with_for_update()
    )
    return await db.scalar(query)


async def list_forms(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    before: uuid.UUID | None,
    limit: int,
    project_id: uuid.UUID | None = None,
) -> list[Form]:
    """Newest first. Ids are UUID v7, so id order is creation order."""
    query = select(Form).where(Form.workspace_id == workspace_id)
    if project_id is not None:
        query = query.where(Form.project_id == project_id)
    if before is not None:
        query = query.where(Form.id < before)
    return list(await db.scalars(query.order_by(Form.id.desc()).limit(limit + 1)))


async def get_form_version(
    db: AsyncSession, workspace_id: uuid.UUID, version_id: uuid.UUID
) -> FormVersion | None:
    query = select(FormVersion).where(
        FormVersion.id == version_id, FormVersion.workspace_id == workspace_id
    )
    return await db.scalar(query)


async def get_drafts(
    db: AsyncSession, form_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, FormVersion]:
    """The editable draft version of each form that has one."""
    if not form_ids:
        return {}
    query = select(FormVersion).where(
        FormVersion.form_id.in_(form_ids), FormVersion.published_at.is_(None)
    )
    return {v.form_id: v for v in await db.scalars(query)}


async def next_version_number(db: AsyncSession, form_id: uuid.UUID) -> int:
    latest = await db.scalar(
        select(func.max(FormVersion.version)).where(FormVersion.form_id == form_id)
    )
    return (latest or 0) + 1


async def get_versions(
    db: AsyncSession, version_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, FormVersion]:
    if not version_ids:
        return {}
    query = select(FormVersion).where(FormVersion.id.in_(version_ids))
    return {v.id: v for v in await db.scalars(query)}


async def list_template_sectors(db: AsyncSession) -> list[FormTemplateSector]:
    return list(await db.scalars(select(FormTemplateSector).order_by(FormTemplateSector.position)))


async def list_templates(db: AsyncSession) -> list[FormTemplate]:
    return list(await db.scalars(select(FormTemplate).order_by(FormTemplate.position)))


async def get_template_sector_by_code(db: AsyncSession, code: str) -> FormTemplateSector | None:
    return await db.scalar(select(FormTemplateSector).where(FormTemplateSector.code == code))


async def get_template_by_code(db: AsyncSession, code: str) -> FormTemplate | None:
    return await db.scalar(select(FormTemplate).where(FormTemplate.code == code))


# --- Projects (roadmap 2.8) ----------------------------------------------------------------------


async def list_projects(db: AsyncSession, workspace_id: uuid.UUID) -> list[tuple[Project, int]]:
    """The workspace's projects by name, each with how many forms it holds."""
    count = (
        select(func.count(Form.id))
        .where(Form.project_id == Project.id)
        .correlate(Project)
        .scalar_subquery()
    )
    query = (
        select(Project, count)
        .where(Project.workspace_id == workspace_id)
        .order_by(func.lower(Project.name), Project.id)
    )
    return [(p, int(n)) for p, n in (await db.execute(query)).all()]


async def get_project(
    db: AsyncSession, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> Project | None:
    query = select(Project).where(Project.id == project_id, Project.workspace_id == workspace_id)
    return await db.scalar(query)


async def project_name_taken(
    db: AsyncSession, workspace_id: uuid.UUID, name: str, *, other_than: uuid.UUID | None = None
) -> bool:
    query = select(Project.id).where(
        Project.workspace_id == workspace_id, func.lower(Project.name) == name.lower()
    )
    if other_than is not None:
        query = query.where(Project.id != other_than)
    return await db.scalar(query.limit(1)) is not None


async def count_project_forms(db: AsyncSession, project_id: uuid.UUID) -> int:
    query = select(func.count(Form.id)).where(Form.project_id == project_id)
    return int(await db.scalar(query) or 0)
