"""POST /forms/import: starter fields from a spreadsheet, form_editor only, nothing stored."""

import base64

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.forms.models import Form
from app.modules.workspaces.models import Workspace
from tests.conftest import add_member, sign_in

URL = "/api/v1/forms/import"
CSV = b"Tanggal,Nama petani,Luas (ha),Kondisi\n2026-11-01,Ujang,1.5,Sehat\n"


def _body(content: bytes, filename: str = "rekap.csv") -> dict[str, str]:
    return {"filename": filename, "content_base64": base64.b64encode(content).decode()}


async def _as(client: AsyncClient, db: AsyncSession, org: Workspace, role: str) -> AsyncClient:
    email = f"{role}@contoh.id"
    await add_member(db, org.id, email=email, role=role)
    return await sign_in(client, email, org.id)


async def test_reads_fields_without_storing_a_form(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    editor = await _as(client, db, organization, "form_editor")
    response = await editor.post(URL, json=_body(CSV))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["layout"] == "columns"
    assert [f["label"] for f in data["fields"]] == ["Tanggal", "Nama petani", "Luas", "Kondisi"]
    assert response.json()["message"] == "4 isian terbaca dari berkas."
    assert await db.scalar(select(func.count()).select_from(Form)) == 0


async def test_unreadable_file_is_422_with_a_reason(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    editor = await _as(client, db, organization, "form_editor")
    response = await editor.post(URL, json=_body(b"%PDF-1.4", "a.pdf"))
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "import_file_invalid"
    bad = await editor.post(URL, json={"filename": "a.csv", "content_base64": "@@@"})
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["code"] == "import_file_invalid"


async def test_reviewer_cannot_import(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    reviewer = await _as(client, db, organization, "reviewer")
    assert (await reviewer.post(URL, json=_body(CSV))).status_code == 403


async def test_needs_a_session(client: AsyncClient) -> None:
    assert (await client.post(URL, json=_body(CSV))).status_code == 401
