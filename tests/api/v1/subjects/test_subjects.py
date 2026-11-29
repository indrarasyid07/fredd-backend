"""Subjects (fitur umum Fase 2): a report's subject field links it to a subject, found by code or
name ignoring case or made when new; the dashboard lists, edits and archives subjects and reads
a subject's history; other workspaces see nothing."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.extension_workers.models import ExtensionWorker
from app.modules.forms import service as forms
from app.modules.forms.models import FormVersion
from app.modules.forms.schemas import FormDefinition
from app.modules.reports import service as reports
from app.modules.reports.models import Report
from app.modules.workspaces.models import Workspace
from tests.conftest import add_member, sign_in

URL = "/api/v1/subjects"
DEFINITION = FormDefinition.model_validate(
    {
        "fields": [
            {
                "key": "pasien",
                "type": "short_text",
                "label": "Pasien",
                "question": "Pasien mana? Ketik kode atau nama.",
                "role": "subject",
                "subject_kind": "pasien",
            },
            {
                "key": "berat",
                "type": "number",
                "label": "Berat",
                "question": "Berat?",
                "unit": "kg",
            },
        ]
    }
)


class Clinic:
    def __init__(self, workspace: Workspace, form_id: Any, version_id: Any, worker_id: Any):
        self.workspace, self.form_id, self.version_id, self.worker_id = (
            workspace,
            form_id,
            version_id,
            worker_id,
        )

    async def report(self, db: AsyncSession, patient: str, weight: str = "4") -> Report:
        return await reports.create_report(
            db,
            workspace_id=self.workspace.id,
            form_id=self.form_id,
            form_version_id=self.version_id,
            definition=DEFINITION,
            extension_worker_id=self.worker_id,
            conversation_id=None,
            answers={"pasien": patient, "berat": weight},
        )


async def _clinic(db: AsyncSession, workspace: Workspace) -> Clinic:
    form = await forms.create_form(db, workspace.id, None, "Catatan Pasien", DEFINITION)
    version = await db.scalar(select(FormVersion).where(FormVersion.form_id == form.id))
    worker = ExtensionWorker(workspace_id=workspace.id, name="Perawat Sari", telegram_user_id="5")
    db.add(worker)
    await db.flush()
    assert version is not None
    return Clinic(workspace, form.id, version.id, worker.id)


async def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] and body["errors"] == []
    return body


async def test_reports_link_to_one_subject_and_its_history(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: Any
) -> None:
    clinic = await _clinic(db, organization)
    first = await clinic.report(db, " Mochi ")
    second = await clinic.report(db, "MOCHI", "4.4")
    other = await clinic.report(db, "Bruno")
    assert first.subject_id is not None and first.subject_id == second.subject_id
    assert other.subject_id not in (None, first.subject_id)
    await sign_in(client, user.email, organization.id)

    kinds = (await _ok(await client.get(f"{URL}/kinds")))["data"]
    assert kinds == [{"kind": "pasien", "label": "Pasien", "count": 2}]
    mochi = (await _ok(await client.get(f"{URL}/{first.subject_id}")))["data"]
    assert (mochi["code"], mochi["name"], mochi["report_count"]) == ("Mochi", "Mochi", 2)
    found = (await _ok(await client.get(URL, params={"kind": "pasien", "q": "moc"})))["data"]
    assert [s["code"] for s in found] == ["Mochi"]

    history = await _ok(await client.get("/api/v1/reports", params={"subject_id": mochi["id"]}))
    assert {r["id"] for r in history["data"]} == {str(first.id), str(second.id)}
    assert history["data"][0]["subject"]["code"] == "Mochi"
    detail = (await _ok(await client.get(f"/api/v1/reports/{first.id}")))["data"]
    assert detail["subject"] == {
        "id": mochi["id"],
        "kind": "pasien",
        "code": "Mochi",
        "name": "Mochi",
    }

    # A corrected subject answer moves the report.
    moved = await client.post(
        f"/api/v1/reports/{first.id}/corrections",
        json={"field_key": "pasien", "value": "bruno", "reason": "Salah pasien"},
    )
    assert (await _ok(moved))["data"]["subject"]["code"] == "Bruno"


async def test_create_edit_and_archive(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: Any
) -> None:
    await sign_in(client, user.email, organization.id)
    made = await client.post(
        URL,
        json={
            "kind": "batch",
            "code": "B-24118",
            "name": "Parasetamol 500",
            "attributes": {"lini": "2"},
        },
    )
    batch = (await _ok(made))["data"]
    assert (batch["kind"], batch["status"], batch["attributes"]) == (
        "batch",
        "active",
        {"lini": "2"},
    )
    twin = await client.post(URL, json={"kind": "batch", "code": "b-24118"})
    assert twin.status_code == 409 and twin.json()["errors"][0]["code"] == "subject_code_taken"

    edited = await client.patch(
        f"{URL}/{batch['id']}",
        json={"attributes": {"lini": "3", "ukuran": 1200}, "status": "archived"},
    )
    data = (await _ok(edited))["data"]
    assert data["attributes"] == {"lini": "3", "ukuran": 1200} and data["status"] == "archived"
    assert (await _ok(await client.get(f"{URL}/kinds")))["data"] == []  # active only


async def test_reviewer_reads_only_and_other_workspaces_see_nothing(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    clinic = await _clinic(db, organization)
    report = await clinic.report(db, "Mochi")
    reviewer = await add_member(db, organization.id, email="rina@example.com", role="reviewer")
    await sign_in(client, reviewer.email, organization.id)
    assert (await client.get(f"{URL}/{report.subject_id}")).status_code == 200
    assert (await client.post(URL, json={"kind": "pasien", "code": "X"})).status_code == 403

    other = Workspace(name="Klinik Lain", type="organization")
    db.add(other)
    await db.flush()
    stranger = await add_member(db, other.id, email="ujang@example.com", role="admin")
    await sign_in(client, stranger.email, other.id)
    assert (await client.get(f"{URL}/{report.subject_id}")).status_code == 404
    assert (await _ok(await client.get(URL)))["data"] == []
