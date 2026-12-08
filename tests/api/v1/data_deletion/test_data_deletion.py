"""Penghapusan data organisasi (B-XXX): admins only, the name typed, one scheduled at a time,
cancellable, carried out after the grace period with files and emails, other workspaces kept."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.audit.models import AuditLog
from app.modules.auth.models import User
from app.modules.data_deletion import service
from app.modules.reports.models import Report, ReportPhoto
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import _topic
from tests.conftest import MemoryStorage, Outbox, add_member, sign_in

URL = "/api/v1/data-deletion"
NAME = "Dinas Pertanian Cianjur"


@pytest.fixture
async def admin(client: AsyncClient, organization: Workspace, user: User) -> AsyncClient:
    return await sign_in(client, user.email, organization.id)


async def _count(db: AsyncSession, model: type, workspace: Workspace) -> int:
    q = select(func.count()).select_from(model).where(model.workspace_id == workspace.id)  # type: ignore[attr-defined]
    return await db.scalar(q) or 0


async def test_the_name_must_match_and_only_one_is_scheduled(
    admin: AsyncClient, outbox: Outbox
) -> None:
    wrong = await admin.post(URL, json={"confirm_name": "Dinas Lain"})
    assert wrong.status_code == 422
    assert wrong.json()["errors"][0]["code"] == "deletion_name_mismatch"

    ok = await admin.post(URL, json={"confirm_name": f"  {NAME} "})
    assert ok.status_code == 200, ok.text
    data = ok.json()["data"]
    assert data["status"] == "scheduled"
    assert [s for _, s, _ in outbox] == ["Penghapusan data organisasi dijadwalkan"]

    again = await admin.post(URL, json={"confirm_name": NAME})
    assert again.status_code == 409

    state = (await admin.get(URL)).json()["data"]
    assert state["current"]["id"] == data["id"] and state["grace_days"] == 7


async def test_cancel(admin: AsyncClient, outbox: Outbox) -> None:
    assert (await admin.post(f"{URL}/cancel")).status_code == 404
    await admin.post(URL, json={"confirm_name": NAME})
    cancelled = (await admin.post(f"{URL}/cancel")).json()["data"]
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_at"]
    assert (await admin.post(URL, json={"confirm_name": NAME})).status_code == 200


async def test_runs_after_the_grace_period(
    admin: AsyncClient,
    db: AsyncSession,
    organization: Workspace,
    outbox: Outbox,
    media_store: MemoryStorage,
) -> None:
    topic = await _topic(db, organization)
    report = await topic.report(db)
    db.add(ReportPhoto(report_id=report.id, field_key="photos", position=0, object_key="p/1.jpg"))
    await media_store.put("p/1.jpg", b"x", "image/jpeg")
    other = Workspace(name="Lain", type="organization")
    db.add(other)
    await db.flush()
    theirs = await _topic(db, other, worker_name="Rudi")
    await theirs.report(db)
    await db.commit()

    await admin.post(URL, json={"confirm_name": NAME})
    assert await service.run_due(db) == 0  # still in the grace period
    assert await _count(db, Report, organization) == 1

    assert await service.run_due(db, now=now_utc() + timedelta(days=8)) == 1
    assert await _count(db, Report, organization) == 0
    assert await _count(db, Report, other) == 1  # another organization is untouched
    assert "p/1.jpg" not in media_store.objects
    state = (await admin.get(URL)).json()["data"]
    assert state["current"]["status"] == "done"
    assert state["current"]["counts"]["reports"] == 1
    assert state["current"]["counts"]["photos"] >= 1  # the answers carry photos too
    assert outbox[-1][1] == "Penghapusan data organisasi selesai"
    assert "1 laporan" in outbox[-1][2]
    actions = await db.scalars(
        select(AuditLog.action).where(AuditLog.workspace_id == organization.id)
    )
    assert {"data.deletion_requested", "data.deletion_done"} <= set(actions)


async def test_admins_only(client: AsyncClient, db: AsyncSession, organization: Workspace) -> None:
    await add_member(db, organization.id, email="rani@contoh.id", role="form_editor")
    await db.commit()
    await sign_in(client, "rani@contoh.id", organization.id)
    assert (await client.get(URL)).status_code == 403
    assert (await client.post(URL, json={"confirm_name": NAME})).status_code == 403
