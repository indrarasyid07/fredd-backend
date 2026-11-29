"""Review queue (roadmap 5.3): a report starts `auto_approved` or `needs_review`, a reviewer
approves it (locked like a verification) or rejects it with a reason, "Setujui yang lolos"
approves every passing report at once, and a rejected report leaves the dashboard."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.dashboard import service as dashboard
from app.modules.reports.models import Report
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import URL, Topic
from tests.conftest import add_member, sign_in

NOW = datetime(2026, 11, 18, 3, 30, tzinfo=UTC)


async def _waiting(db: AsyncSession, topic: Topic, **kw: Any) -> Report:
    return await topic.report(db, needs_review=True, review_reasons=["rule:0"], **kw)


async def _reject(client: AsyncClient, report: Report, reason: str = "Foto bukan lahan ini"):  # noqa: ANN202
    return await client.post(f"{URL}/{report.id}/reject", json={"reason": reason})


async def test_new_reports_get_a_status_and_the_list_filters_it(
    admin: AsyncClient, db: AsyncSession, topic: Topic
) -> None:
    passing = await topic.report(db)
    waiting = await _waiting(db, topic)
    assert (passing.review_status, waiting.review_status) == ("auto_approved", "needs_review")

    rows = (await admin.get(URL, params={"review_status": "needs_review"})).json()["data"]
    assert [r["id"] for r in rows] == [str(waiting.id)]
    assert rows[0]["review_status"] == "needs_review"
    assert rows[0]["review_reason"] == "Aturan: Kondisi tanaman = Terserang"
    both = await admin.get(
        URL, params=[("review_status", "needs_review"), ("review_status", "auto_approved")]
    )
    assert len(both.json()["data"]) == 2
    bad = await admin.get(URL, params={"review_status": "nope"})
    assert bad.status_code == 422


async def test_approve_locks_the_report(admin: AsyncClient, db: AsyncSession, topic: Topic) -> None:
    report = await _waiting(db, topic)
    response = await admin.post(f"{URL}/{report.id}/approve")
    assert response.status_code == 200 and response.json()["message"] == "Laporan disetujui."
    data = response.json()["data"]
    assert data["review"]["status"] == "approved"
    assert data["verification"]["verified"] is True
    assert data["verification"]["verified_by"] == "Dina Admin"
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "report.approved"))

    again = await admin.post(f"{URL}/{report.id}/approve")
    assert again.status_code == 409
    assert again.json()["errors"][0]["code"] == "report_already_verified"
    assert (await _reject(admin, report)).status_code == 409


async def test_reject_keeps_the_reason_and_is_final(
    admin: AsyncClient, db: AsyncSession, topic: Topic
) -> None:
    report = await _waiting(db, topic)
    response = await _reject(admin, report, "  Foto bukan lahan ini  ")
    assert response.status_code == 200
    review = response.json()["data"]["review"]
    assert review["status"] == "rejected"
    assert (review["rejection_reason"], review["rejected_by"]) == (
        "Foto bukan lahan ini",
        "Dina Admin",
    )
    assert review["rejected_at"] is not None
    log = await db.scalar(select(AuditLog).where(AuditLog.action == "report.rejected"))
    assert log is not None and log.details["reason"] == "Foto bukan lahan ini"

    for attempt in (
        await _reject(admin, report),
        await admin.post(f"{URL}/{report.id}/approve"),
        await admin.post(f"{URL}/{report.id}/verify"),
        await admin.post(
            f"{URL}/{report.id}/corrections",
            json={"field_key": "land_area", "value": "2", "reason": "Salah ketik"},
        ),
    ):
        assert attempt.status_code == 409
        assert attempt.json()["errors"][0]["code"] == "report_already_rejected"


async def test_reject_needs_a_reason(admin: AsyncClient, db: AsyncSession, topic: Topic) -> None:
    report = await _waiting(db, topic)
    assert (await _reject(admin, report, "ok")).status_code == 422
    await db.refresh(report)
    assert report.review_status == "needs_review"


async def test_approve_passing_only_takes_passing_reports_in_the_window(
    admin: AsyncClient, db: AsyncSession, topic: Topic
) -> None:
    early = NOW - timedelta(days=3)
    passing = [await topic.report(db, received_at=NOW) for _ in range(2)]
    old = await topic.report(db, received_at=early)
    waiting = await _waiting(db, topic, received_at=NOW)

    body = {"since": (NOW - timedelta(days=1)).isoformat(), "until": NOW.isoformat()}
    assert (await admin.post(f"{URL}/approve-passing", json=body)).json()["data"] == {
        "approved": 0
    }  # `until` is exclusive
    body["until"] = (NOW + timedelta(minutes=1)).isoformat()
    response = await admin.post(f"{URL}/approve-passing", json=body)
    assert response.status_code == 200
    assert response.json()["data"] == {"approved": 2}
    assert response.json()["message"] == "2 laporan disetujui."

    for report in (*passing, old, waiting):
        await db.refresh(report)
    assert {r.review_status for r in passing} == {"approved"}
    assert all(r.verified_at is not None for r in passing)
    assert (old.review_status, waiting.review_status) == ("auto_approved", "needs_review")
    someone_else = await admin.post(
        f"{URL}/approve-passing", json={"extension_worker_id": str(uuid4())}
    )
    assert someone_else.json()["data"] == {"approved": 0}
    log = await db.scalar(select(AuditLog).where(AuditLog.action == "report.approved_passing"))
    assert log is not None and log.details["count"] == 2


async def test_summary_counts_each_status(
    admin: AsyncClient, db: AsyncSession, topic: Topic
) -> None:
    await topic.report(db)
    await topic.report(db)
    approved = await _waiting(db, topic)
    rejected = await _waiting(db, topic)
    await _waiting(db, topic)
    assert (await admin.post(f"{URL}/{approved.id}/approve")).status_code == 200
    assert (await _reject(admin, rejected)).status_code == 200

    response = await admin.get(f"{URL}/review-summary")
    assert response.status_code == 200
    assert response.json()["data"] == {
        "total": 5,
        "auto_approved": 2,
        "needs_review": 1,
        "re_requested": 0,
        "approved": 1,
        "rejected": 1,
    }
    mine = await admin.get(
        f"{URL}/review-summary", params={"extension_worker_id": str(topic.worker.id)}
    )
    assert mine.json()["data"]["total"] == 5
    nobody = await admin.get(f"{URL}/review-summary", params={"extension_worker_id": str(uuid4())})
    assert nobody.json()["data"]["total"] == 0


async def test_rejected_reports_leave_the_dashboard(
    admin: AsyncClient, db: AsyncSession, topic: Topic, organization: Workspace
) -> None:
    kept = await topic.report(db, received_at=NOW - timedelta(minutes=30))
    dropped = await topic.report(db, received_at=NOW - timedelta(minutes=20))
    assert (await _reject(admin, dropped)).status_code == 200

    summary = await dashboard.summary(db, organization.id, now=NOW)
    assert summary.kpis.reports_today.value == 1
    assert kept.review_status == "auto_approved"


async def test_reviewers_may_decide_and_others_may_not(
    client: AsyncClient, db: AsyncSession, topic: Topic, organization: Workspace
) -> None:
    report = await _waiting(db, topic)
    assert (await client.post(f"{URL}/{report.id}/approve")).status_code == 401

    other = Workspace(name="Dinas Lain", type="organization")
    db.add(other)
    await db.flush()
    await add_member(db, other.id, email="x@contoh.id", role="admin")
    await sign_in(client, "x@contoh.id", other.id)
    assert (await client.post(f"{URL}/{report.id}/approve")).status_code == 404
    assert (await _reject(client, report)).status_code == 404
    assert (await client.post(f"{URL}/approve-passing", json={})).json()["data"] == {"approved": 0}

    await add_member(db, organization.id, email="r@contoh.id", role="reviewer")
    await sign_in(client, "r@contoh.id", organization.id)
    assert (await _reject(client, report)).status_code == 200
