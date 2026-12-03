"""Projects: folders that group the workspace's forms (roadmap 2.8, D9). Any member lists them;
form_editor and up create, rename and delete. Deleting a project keeps its forms."""

import uuid
from typing import Any

from fastapi import APIRouter

from app.api.deps import DB, EditorMember, ReviewerMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.forms import service
from app.modules.forms.schemas import ProjectIn, ProjectOut

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR, 404: _ERR, 409: _ERR, 422: _ERR}


@router.get("", response_model=ApiResponse[list[ProjectOut]], responses=_GUARDS)
async def list_projects(member: ReviewerMember, db: DB):
    """All projects of the workspace by name, with how many forms each holds."""
    return ok(await service.list_projects(db, member.workspace.id))


@router.post("", response_model=ApiResponse[ProjectOut], responses=_GUARDS)
async def create_project(body: ProjectIn, member: EditorMember, db: DB):
    project = await service.create_project(db, member.workspace.id, member.member.user_id, body)
    return ok(project, message="Proyek dibuat.")


@router.patch("/{project_id}", response_model=ApiResponse[ProjectOut], responses=_GUARDS)
async def rename_project(project_id: uuid.UUID, body: ProjectIn, member: EditorMember, db: DB):
    project = await service.rename_project(
        db, member.workspace.id, member.member.user_id, project_id, body
    )
    return ok(project, message="Nama proyek diubah.")


@router.delete("/{project_id}", response_model=ApiResponse[None], responses=_GUARDS)
async def delete_project(project_id: uuid.UUID, member: EditorMember, db: DB):
    moved = await service.delete_project(db, member.workspace.id, member.member.user_id, project_id)
    note = f" {moved} struktur kini tanpa proyek." if moved else ""
    return ok(None, message=f"Proyek dihapus.{note}")
