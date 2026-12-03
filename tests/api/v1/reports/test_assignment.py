"""The follow-up officer of a report (roadmap 5.6, D15): a workspace member is assigned with a
note, reminded, replaced, and the report is marked handled. The officer gets an email."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.reports.models import ReportAssignment
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import Topic
from tests.conftest import Outbox, add_member, sign_in

URL = "/api/v1/reports"


@pytest.fixture
async def officers(db: AsyncSession, organization: Workspace) -> dict[str, str]:
    rina = await add_member(db, organization.id, email="rina@contoh.id", role="reviewer")
    agus = await add_member(db, organization.id, email="agus@contoh.id", role="form_editor")
    return {"rina": str(rina.id), "agus": str(agus.id)}


async def test_assign_remind_reassign_resolve(
    admin: AsyncClient,
    db: AsyncSession,
    topic: Topic,
    officers: dict[str, str],
    outbox: Outbox,
    organization: Workspace,
) -> None:
    report = await topic.report(db)
    base = f"{URL}/{report.id}/assignment"
    assert (await admin.get(base)).json()["data"] is None

    people = (await admin.get(f"{URL}/assignees")).json()["data"]
    assert {officers["rina"], officers["agus"]} <= {p["user_id"] for p in people}
    assert all("email" not in p for p in people)

    body = {"assignee_user_id": officers["rina"], "note": "  Cek bercak daun di blok B  "}
    assigned = (await admin.put(base, json=body)).json()
    data = assigned["data"]
    assert data["status"] == "assigned" and data["note"] == "Cek bercak daun di blok B"
    assert data["assignee"]["user_id"] == officers["rina"] and data["assigned_by"] == "Dina Admin"
    assert outbox[-1][0] == "rina@contoh.id"
    assert report.code in outbox[-1][1] and "Cek bercak daun" in outbox[-1][2]
    assert f"/app/reports/{report.id}" in outbox[-1][2]

    reminded = (await admin.post(f"{base}/remind")).json()["data"]
    assert reminded["reminders"] == 1 and outbox[-1][1].startswith("Pengingat")
    again = await admin.post(f"{base}/remind")
    assert again.status_code == 409 and again.json()["errors"][0]["code"] == "reminder_too_soon"

    swapped = (await admin.put(base, json={"assignee_user_id": officers["agus"]})).json()["data"]
    assert swapped["assignee"]["user_id"] == officers["agus"] and swapped["reminders"] == 0
    assert outbox[-1][0] == "agus@contoh.id"

    done = (await admin.post(f"{base}/resolve")).json()["data"]
    assert done["status"] == "resolved" and done["resolved_by"] == "Dina Admin"
    late = await admin.post(f"{base}/remind")
    assert late.json()["errors"][0]["code"] == "assignment_resolved"

    actions = set(
        await db.scalars(select(AuditLog.action).where(AuditLog.workspace_id == organization.id))
    )
    assert {"report.assign", "report.remind", "report.reassign", "report.resolve"} <= actions


async def test_reminders_wait_an_hour(
    admin: AsyncClient, db: AsyncSession, topic: Topic, officers: dict[str, str], outbox: Outbox
) -> None:
    report = await topic.report(db)
    base = f"{URL}/{report.id}/assignment"
    await admin.put(base, json={"assignee_user_id": officers["rina"]})
    await admin.post(f"{base}/remind")
    row = await db.scalar(select(ReportAssignment).where(ReportAssignment.report_id == report.id))
    assert row is not None and row.reminded_at is not None
    row.reminded_at -= timedelta(hours=1, minutes=1)
    await db.commit()
    assert (await admin.post(f"{base}/remind")).json()["data"]["reminders"] == 2


async def test_only_members_of_this_workspace(
    admin: AsyncClient, db: AsyncSession, topic: Topic
) -> None:
    report = await topic.report(db)
    other = Workspace(name="Dinas Lain", type="organization")
    db.add(other)
    await db.flush()
    stranger = await add_member(db, other.id, email="rani@contoh.id", role="admin")
    response = await admin.put(
        f"{URL}/{report.id}/assignment", json={"assignee_user_id": str(stranger.id)}
    )
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert (error["code"], error["field"]) == ("assignee_not_member", "assignee_user_id")
    nothing = await admin.post(f"{URL}/{report.id}/assignment/remind")
    assert nothing.json()["errors"][0]["code"] == "assignment_missing"


async def test_another_workspace_cannot_see_or_assign(
    admin: AsyncClient, db: AsyncSession, topic: Topic, officers: dict[str, str], outbox: Outbox
) -> None:
    report = await topic.report(db)
    await admin.put(f"{URL}/{report.id}/assignment", json={"assignee_user_id": officers["rina"]})
    other = Workspace(name="Dinas Lain", type="organization")
    db.add(other)
    await db.flush()
    await add_member(db, other.id, email="rani@contoh.id", role="admin")
    await sign_in(admin, "rani@contoh.id", other.id)
    base = f"{URL}/{report.id}/assignment"
    assert (await admin.get(base)).status_code == 404
    assert (await admin.post(f"{base}/resolve")).status_code == 404
    people = (await admin.get(f"{URL}/assignees")).json()["data"]
    assert officers["rina"] not in {p["user_id"] for p in people}


async def test_reviewers_can_assign_and_resolve(
    admin: AsyncClient,
    db: AsyncSession,
    topic: Topic,
    officers: dict[str, str],
    outbox: Outbox,
    organization: Workspace,
) -> None:
    report = await topic.report(db)
    await sign_in(admin, "rina@contoh.id", organization.id)
    base = f"{URL}/{report.id}/assignment"
    assert (await admin.put(base, json={"assignee_user_id": officers["rina"]})).status_code == 200
    assert (await admin.post(f"{base}/resolve")).status_code == 200
