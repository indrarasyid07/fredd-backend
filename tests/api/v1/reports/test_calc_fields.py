"""Reports of a structure with computed fields, specification limits and a field left to a
person: the detail flags them, a correction recomputes, and verification waits for the person."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.extension_workers.models import ExtensionWorker
from app.modules.forms import calc
from app.modules.forms import service as forms
from app.modules.forms.models import FormVersion
from app.modules.forms.schemas import FormDefinition
from app.modules.reports import service
from app.modules.reports.models import Report
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import URL
from tests.unit.modules.forms.test_calc import clinic

DEFINITION = FormDefinition.model_validate(clinic())


async def _report(db: AsyncSession, workspace: Workspace, answers: dict[str, Any]) -> Report:
    form = await forms.create_form(db, workspace.id, None, "Catatan Pasien", DEFINITION)
    version = await db.scalar(select(FormVersion).where(FormVersion.form_id == form.id))
    worker = ExtensionWorker(workspace_id=workspace.id, name="Perawat Sari", telegram_user_id="9")
    db.add(worker)
    await db.flush()
    assert version is not None
    full = calc.apply_formulas(DEFINITION, answers)
    return await service.create_report(
        db,
        workspace_id=workspace.id,
        form_id=form.id,
        form_version_id=version.id,
        definition=DEFINITION,
        extension_worker_id=worker.id,
        conversation_id=None,
        answers=full,
        needs_review=True,
        review_reasons=[
            *(f"out_of_spec:{k}" for k in calc.out_of_spec(DEFINITION, full)),
            *(f"human_only:{k}" for k in calc.missing_human(DEFINITION, full)),
        ],
    )


async def _fix(client: AsyncClient, report: Report, key: str, value: str) -> Any:
    return await client.post(
        f"{URL}/{report.id}/corrections", json={"field_key": key, "value": value, "reason": "Cek"}
    )


async def test_flags_recompute_and_verification_waits_for_the_vet(
    admin: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    report = await _report(db, organization, {"spesies": "kucing", "berat": "4", "suhu": "39.4"})

    detail = (await admin.get(f"{URL}/{report.id}")).json()["data"]
    fields = {f["key"]: f for f in detail["fields"]}
    assert (fields["suhu"]["out_of_spec"], fields["suhu"]["spec"]) == (True, "38,1–39,2 °C")
    assert (fields["dosis"]["computed"], fields["dosis"]["display"]) == (True, "0,4 mg")
    assert fields["asesmen"]["human_only"] and fields["asesmen"]["value"] is None
    reasons = detail["review"]["reasons"]
    assert "Suhu di luar batas spesifikasi" in reasons
    assert "Asesmen menunggu diisi petugas" in reasons

    refused = await admin.post(f"{URL}/{report.id}/verify")
    assert refused.status_code == 409
    assert refused.json()["errors"][0]["code"] == "human_fields_missing"

    # A computed value follows its inputs and is never corrected directly.
    assert (await _fix(admin, report, "dosis", "5")).status_code == 422
    fixed = (await _fix(admin, report, "berat", "5")).json()["data"]
    assert {f["key"]: f["display"] for f in fixed["fields"]}["dosis"] == "0,5 mg"

    assert (await _fix(admin, report, "asesmen", "Demam ringan, observasi")).status_code == 200
    # The temperature outside its limits opened a finding: verification waits for it too.
    still = await admin.post(f"{URL}/{report.id}/verify")
    assert still.json()["errors"][0]["code"] == "findings_open"
    (finding,) = (await admin.get(f"{URL}/{report.id}")).json()["data"]["findings"]
    closed = await admin.patch(
        f"/api/v1/findings/{finding['id']}",
        json={"status": "resolved", "resolution": "Diperiksa ulang, demam ringan"},
    )
    assert closed.status_code == 200, closed.text
    verified = await admin.post(f"{URL}/{report.id}/verify")
    assert verified.status_code == 200, verified.text
