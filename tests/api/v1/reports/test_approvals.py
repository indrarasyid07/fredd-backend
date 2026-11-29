"""Approval chain (fitur umum Fase 5): signatures in order, each by a member named for its step
and with that member's password; the last one verifies the report; values lock from the first."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.auth.models import User
from app.modules.extension_workers.models import ExtensionWorker
from app.modules.forms import service as forms
from app.modules.forms.schemas import ApprovalStep, FormSettings
from app.modules.reports import service as reports
from app.modules.workspaces.models import Workspace
from tests.api.v1.subjects.test_subjects import DEFINITION
from tests.conftest import PASSWORD, add_member, sign_in

URL = "/api/v1/reports"


async def _report(db: AsyncSession, workspace: Workspace, user: User, qa: User) -> Any:
    steps = [
        ApprovalStep(name="Penyelia", user_ids=[user.id]),
        ApprovalStep(name="QA", user_ids=[qa.id]),
    ]
    form = await forms.create_form(
        db, workspace.id, user.id, "Rilis Batch", DEFINITION,
        settings=FormSettings(approval_steps=steps),
    )  # fmt: skip
    detail = await forms.publish_form(db, workspace.id, user.id, form.id)
    worker = ExtensionWorker(workspace_id=workspace.id, name="Operator Andi", telegram_user_id="8")
    db.add(worker)
    await db.flush()
    assert detail.current_version_id is not None
    return await reports.create_report(
        db, workspace_id=workspace.id, form_id=form.id, form_version_id=detail.current_version_id,
        definition=DEFINITION, extension_worker_id=worker.id, conversation_id=None,
        answers={"pasien": "B-24118", "berat": "500"},
    )  # fmt: skip


async def test_signatures_in_order_verify_the_report(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    qa = await add_member(db, organization.id, email="qa@example.com", role="reviewer")
    report = await _report(db, organization, user, qa)
    url = f"{URL}/{report.id}"

    await sign_in(client, user.email, organization.id)
    detail = (await client.get(url)).json()["data"]
    approval = detail["approval"]
    assert [s["name"] for s in approval["steps"]] == ["Penyelia", "QA"] and approval["current"] == 0
    assert approval["steps"][1]["signers"][0]["id"] == str(qa.id)
    plain = await client.post(f"{url}/verify")
    assert plain.status_code == 409 and plain.json()["errors"][0]["code"] == "approval_required"

    wrong = await client.post(f"{url}/sign", json={"password": "salah-sekali"})
    assert wrong.status_code == 422 and wrong.json()["errors"][0]["code"] == "wrong_password"
    first = await client.post(
        f"{url}/sign", json={"password": PASSWORD, "comment": "Proses sesuai"}
    )
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["approval"]["current"] == 1 and data["verification"]["verified"] is False
    assert data["approval"]["steps"][0]["signed_by"]["id"] == str(user.id)

    # Values are locked from the first signature; the next step is QA's, not mine.
    fix = await client.post(
        f"{url}/corrections", json={"field_key": "berat", "value": "510", "reason": "Ralat"}
    )
    assert fix.status_code == 409 and fix.json()["errors"][0]["code"] == "report_signed"
    mine = await client.post(f"{url}/sign", json={"password": PASSWORD})
    assert mine.status_code == 403 and mine.json()["errors"][0]["code"] == "not_your_step"

    await sign_in(client, qa.email, organization.id)
    last = await client.post(f"{url}/sign", json={"password": PASSWORD})
    assert last.status_code == 200, last.text
    final = last.json()["data"]
    assert final["verification"]["verified"] is True and final["approval"]["current"] is None
    actions = (
        await db.scalars(select(AuditLog.action).where(AuditLog.target == str(report.id)))
    ).all()
    assert actions.count("report.signed") == 2 and "report.verified" in actions


async def test_structure_without_chain_refuses_sign(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    from tests.api.v1.subjects.test_subjects import _clinic

    report = await (await _clinic(db, organization)).report(db, "Mochi")
    await sign_in(client, user.email, organization.id)
    refused = await client.post(f"{URL}/{report.id}/sign", json={"password": PASSWORD})
    assert refused.status_code == 409 and refused.json()["errors"][0]["code"] == "approval_not_set"
    assert (await client.get(f"{URL}/{report.id}")).json()["data"]["approval"] is None
