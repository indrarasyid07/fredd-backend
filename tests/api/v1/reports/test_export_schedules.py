"""Scheduled downloads (B-XXX): next run times, checks on create, one export per due schedule,
the email to recipients and their access to the file, pause, delete and the workspace boundary."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session as db_session
from app.modules.auth.models import User
from app.modules.reports import export_schedules, report_exports
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import NOON, URL, Topic
from tests.conftest import Outbox, add_member, sign_in

SCHEDULES = f"{URL}/export-schedules"
JAKARTA = ZoneInfo("Asia/Jakarta")


@pytest.fixture(autouse=True)
def _session(monkeypatch: pytest.MonkeyPatch, db: AsyncSession) -> None:
    monkeypatch.setattr(report_exports, "now_utc", lambda: NOON)

    @asynccontextmanager
    async def test_session() -> AsyncIterator[AsyncSession]:
        yield db

    monkeypatch.setattr(db_session, "open_session", test_session)


def test_next_run_and_range() -> None:
    # Wednesday 18 Nov 2026, 12:00 Jakarta.
    assert export_schedules.next_run("daily", None, 7, JAKARTA, NOON) == datetime(
        2026, 11, 19, 7, tzinfo=JAKARTA
    )
    assert export_schedules.next_run("daily", None, 13, JAKARTA, NOON) == datetime(
        2026, 11, 18, 13, tzinfo=JAKARTA
    )
    assert export_schedules.next_run("weekly", 0, 7, JAKARTA, NOON) == datetime(
        2026, 11, 23, 7, tzinfo=JAKARTA
    )
    first, last = export_schedules.run_range("weekly", NOON, JAKARTA)
    assert (first.isoformat(), last.isoformat()) == ("2026-11-11", "2026-11-17")


async def _create(admin: AsyncClient, topic: Topic, user: User, **kw: object) -> dict:
    body = {
        "form_id": str(topic.form.id),
        "format": "csv",
        "frequency": "daily",
        "hour": 7,
        "recipient_user_ids": [str(user.id)],
        **kw,
    }
    response = await admin.post(SCHEDULES, json=body)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_create_checks_recipients_and_weekday(
    admin: AsyncClient, db: AsyncSession, topic: Topic, user: User
) -> None:
    stranger = await add_member(db, (await _other(db)).id, email="x@contoh.id", role="admin")
    await db.commit()
    body = {
        "form_id": str(topic.form.id),
        "frequency": "daily",
        "recipient_user_ids": [str(stranger.id)],
    }
    bad = await admin.post(SCHEDULES, json=body)
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["field"] == "recipient_user_ids"

    weekly = await admin.post(
        SCHEDULES, json={**body, "frequency": "weekly", "recipient_user_ids": [str(user.id)]}
    )
    assert weekly.json()["errors"][0]["field"] == "weekday"

    data = await _create(admin, topic, user)
    assert data["active"] and data["form_name"] == "Survei Tanaman"
    assert [s["id"] for s in (await admin.get(SCHEDULES)).json()["data"]] == [data["id"]]


async def _other(db: AsyncSession) -> Workspace:
    other = Workspace(name="Lain", type="organization")
    db.add(other)
    await db.flush()
    return other


async def test_a_due_schedule_makes_a_file_and_emails_recipients(
    admin: AsyncClient,
    client: AsyncClient,
    db: AsyncSession,
    topic: Topic,
    user: User,
    organization: Workspace,
    outbox: Outbox,
) -> None:
    rani = await add_member(db, organization.id, email="rani@contoh.id", role="reviewer")
    await db.commit()
    data = await _create(admin, topic, user, recipient_user_ids=[str(rani.id)])
    run_at = datetime.fromisoformat(data["next_run_at"]) + timedelta(minutes=1)
    await topic.report(db, received_at=run_at - timedelta(days=1))  # "yesterday" of the run
    await topic.report(db, received_at=run_at - timedelta(days=3))  # earlier: not in the file
    await db.commit()

    assert await export_schedules.start_due(db, now=NOON) == []  # not due yet
    started = await export_schedules.start_due(db, now=run_at)
    assert len(started) == 1
    await report_exports.run_export(db, started[0])

    to, subject, body = outbox[-1]
    assert to == "rani@contoh.id" and subject == "Laporan terjadwal: Survei Tanaman"
    assert f"/app/reports/exports/{started[0]}" in body

    await sign_in(client, "rani@contoh.id", organization.id)  # a reviewer, but a recipient
    status = (await client.get(f"{URL}/exports/{started[0]}")).json()["data"]
    assert status["status"] == "done" and status["row_count"] == 1
    assert (await client.get(f"{URL}/exports/{started[0]}/download")).status_code == 200

    again = await export_schedules.start_due(db, now=run_at)
    assert again == []  # moved to the next day


async def test_pause_and_delete(admin: AsyncClient, topic: Topic, user: User) -> None:
    data = await _create(admin, topic, user)
    paused = await admin.patch(f"{SCHEDULES}/{data['id']}", json={"active": False})
    assert paused.json()["data"]["active"] is False
    assert (await admin.delete(f"{SCHEDULES}/{data['id']}")).status_code == 200
    assert (await admin.delete(f"{SCHEDULES}/{data['id']}")).status_code == 404


async def test_another_workspace_sees_nothing(
    client: AsyncClient, admin: AsyncClient, db: AsyncSession, topic: Topic, user: User
) -> None:
    data = await _create(admin, topic, user)
    other = await _other(db)
    await add_member(db, other.id, email="budi@contoh.id", role="admin")
    await db.commit()
    await sign_in(client, "budi@contoh.id", other.id)
    assert (await client.get(SCHEDULES)).json()["data"] == []
    assert (await client.delete(f"{SCHEDULES}/{data['id']}")).status_code == 404
