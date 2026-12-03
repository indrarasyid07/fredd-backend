"""Projects: folders of forms (roadmap 2.8, D9). One project per form at most; deleting a project
keeps its forms."""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.workspaces.models import Workspace
from tests.conftest import add_member, sign_in

URL = "/api/v1/projects"
FORMS = "/api/v1/forms"


@pytest.fixture
async def editor(client: AsyncClient, db: AsyncSession, organization: Workspace) -> AsyncClient:
    await add_member(db, organization.id, email="fajar@contoh.id", role="form_editor")
    return await sign_in(client, "fajar@contoh.id", organization.id)


async def _project(c: AsyncClient, name: str) -> dict[str, Any]:
    response = await c.post(URL, json={"name": name})
    assert response.status_code == 200, response.json()
    return response.json()["data"]


async def _form(c: AsyncClient, name: str, project_id: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name}
    if project_id:
        body["project_id"] = project_id
    response = await c.post(FORMS, json=body)
    assert response.status_code == 200, response.json()
    return response.json()["data"]


async def test_create_list_and_file_forms(editor: AsyncClient) -> None:
    padi = await _project(editor, "  Padi   Jabar 2026 ")
    assert padi["name"] == "Padi Jabar 2026" and padi["form_count"] == 0
    cabai = await _project(editor, "cabai garut")

    survey = await _form(editor, "Survei Padi", padi["id"])
    assert survey["project_id"] == padi["id"]
    loose = await _form(editor, "Catatan")
    assert loose["project_id"] is None

    listed = (await editor.get(URL)).json()["data"]
    assert [(p["name"], p["form_count"]) for p in listed] == [
        ("cabai garut", 0),
        ("Padi Jabar 2026", 1),
    ]
    only = (await editor.get(FORMS, params={"project_id": padi["id"]})).json()["data"]
    assert [f["name"] for f in only] == ["Survei Padi"]

    moved = await editor.put(f"{FORMS}/{loose['id']}/project", json={"project_id": cabai["id"]})
    assert moved.status_code == 200 and moved.json()["data"]["project_id"] == cabai["id"]
    out = await editor.put(f"{FORMS}/{loose['id']}/project", json={"project_id": None})
    assert out.json()["data"]["project_id"] is None


async def test_names_are_unique_per_workspace(editor: AsyncClient) -> None:
    padi = await _project(editor, "Padi")
    duplicate = await editor.post(URL, json={"name": "PADI"})
    assert duplicate.status_code == 409
    assert duplicate.json()["errors"][0]["code"] == "project_name_taken"
    other = await _project(editor, "Jagung")
    clash = await editor.patch(f"{URL}/{other['id']}", json={"name": "padi"})
    assert clash.status_code == 409
    renamed = await editor.patch(f"{URL}/{padi['id']}", json={"name": "Padi 2027"})
    assert renamed.json()["data"]["name"] == "Padi 2027"
    assert (await editor.post(URL, json={"name": "   "})).status_code == 422


async def test_deleting_a_project_keeps_its_forms(
    editor: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    padi = await _project(editor, "Padi")
    survey = await _form(editor, "Survei Padi", padi["id"])
    response = await editor.delete(f"{URL}/{padi['id']}")
    assert response.status_code == 200 and "1 struktur" in response.json()["message"]
    kept = (await editor.get(f"{FORMS}/{survey['id']}")).json()["data"]
    assert kept["project_id"] is None
    actions = await db.scalars(
        select(AuditLog.action).where(AuditLog.workspace_id == organization.id)
    )
    assert {"project.create", "project.delete"} <= set(actions)


async def test_reviewers_only_read(
    editor: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    padi = await _project(editor, "Padi")
    form = await _form(editor, "Survei")
    await add_member(db, organization.id, email="peninjau@contoh.id", role="reviewer")
    await sign_in(editor, "peninjau@contoh.id", organization.id)
    assert (await editor.get(URL)).status_code == 200
    assert (await editor.post(URL, json={"name": "Baru"})).status_code == 403
    assert (await editor.delete(f"{URL}/{padi['id']}")).status_code == 403
    body = {"project_id": padi["id"]}
    assert (await editor.put(f"{FORMS}/{form['id']}/project", json=body)).status_code == 403


async def test_projects_of_another_workspace_are_not_found(
    editor: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    other = Workspace(name="Dinas Lain", type="organization")
    db.add(other)
    await db.flush()
    await add_member(db, other.id, email="rani@contoh.id", role="admin")
    theirs = await _project(await sign_in(editor, "rani@contoh.id", other.id), "Rahasia")

    await sign_in(editor, "fajar@contoh.id", organization.id)
    form = await _form(editor, "Survei")
    assert (await editor.get(URL)).json()["data"] == []
    assert (await editor.patch(f"{URL}/{theirs['id']}", json={"name": "x"})).status_code == 404
    assert (await editor.delete(f"{URL}/{theirs['id']}")).status_code == 404
    body = {"project_id": theirs["id"]}
    moved = await editor.put(f"{FORMS}/{form['id']}/project", json=body)
    assert moved.status_code == 404 and moved.json()["errors"][0]["code"] == "project_not_found"
    created = await editor.post(FORMS, json={"name": "Lain", "project_id": theirs["id"]})
    assert created.status_code == 404
