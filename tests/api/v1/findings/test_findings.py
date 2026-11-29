"""Findings (fitur umum Fase 3): opened by Fluctuz for values outside their limits or by staff,
followed up with an owner, due date and actions, closed with a resolution; a report waits for
its open findings before verification; other workspaces see nothing."""

from datetime import date, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_calc_fields import _report
from tests.conftest import add_member, sign_in

URL = "/api/v1/findings"


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] and body["errors"] == []
    return body["data"]


async def test_out_of_spec_opens_a_finding_followed_up_and_closed(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    report = await _report(db, organization, {"spesies": "kucing", "berat": "4", "suhu": "39.4"})
    await sign_in(client, user.email, organization.id)

    (auto,) = _ok(await client.get(URL))
    assert auto["source"] == "out_of_spec" and auto["field_key"] == "suhu"
    assert auto["title"] == "Suhu 39,4 °C di luar batas 38,1–39,2 °C"
    assert auto["code"].startswith("TM-") and auto["report"]["label"] == report.code
    assert auto["created_by"] is None and auto["status"] == "open"

    late = date.today() - timedelta(days=2)
    data = _ok(
        await client.patch(
            f"{URL}/{auto['id']}",
            json={
                "owner_user_id": str(user.id),
                "due_date": late.isoformat(),
                "status": "in_progress",
                "actions": [{"text": "Ukur ulang suhu"}, {"text": "Cek termometer", "done": True}],
            },
        )
    )
    assert data["owner"]["id"] == str(user.id) and data["overdue"] is True
    assert [a["done"] for a in data["actions"]] == [False, True]
    assert _ok(await client.get(f"{URL}/summary")) == {"open": 1, "overdue": 1, "mine": 1}
    assert [
        f["id"] for f in _ok(await client.get(URL, params={"mine": "true", "overdue": "true"}))
    ] == [auto["id"]]

    no_reason = await client.patch(f"{URL}/{auto['id']}", json={"status": "resolved"})
    assert no_reason.status_code == 422
    assert no_reason.json()["errors"][0]["code"] == "resolution_required"
    done = _ok(
        await client.patch(
            f"{URL}/{auto['id']}", json={"status": "resolved", "resolution": "Termometer diganti"}
        )
    )
    assert done["resolved_by"]["id"] == str(user.id) and done["overdue"] is False
    assert _ok(await client.get(URL)) == []
    assert [f["id"] for f in _ok(await client.get(URL, params={"status": "done"}))] == [auto["id"]]


async def test_manual_finding_from_a_report_blocks_verification(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    report = await _report(
        db, organization, {"spesies": "anjing", "berat": "10", "suhu": "38", "asesmen": "Sehat"}
    )
    await sign_in(client, user.email, organization.id)
    made = _ok(
        await client.post(
            URL,
            json={
                "title": "Luka di kaki belakang",
                "severity": "minor",
                "report_id": str(report.id),
            },
        )
    )
    assert made["source"] == "manual" and made["created_by"]["id"] == str(user.id)
    refused = await client.post(f"/api/v1/reports/{report.id}/verify")
    assert refused.status_code == 409 and refused.json()["errors"][0]["code"] == "findings_open"
    _ok(await client.patch(f"{URL}/{made['id']}", json={"status": "cancelled"}))
    assert (await client.post(f"/api/v1/reports/{report.id}/verify")).status_code == 200


async def test_links_and_isolation(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await _report(db, organization, {"spesies": "kucing", "berat": "4", "suhu": "39.4"})
    other = Workspace(name="Klinik Lain", type="organization")
    db.add(other)
    await db.flush()
    stranger = await add_member(db, other.id, email="ujang@example.com", role="admin")
    await sign_in(client, user.email, organization.id)
    (finding,) = _ok(await client.get(URL))
    bad_owner = await client.patch(
        f"{URL}/{finding['id']}", json={"owner_user_id": str(stranger.id)}
    )
    assert bad_owner.status_code == 422

    await sign_in(client, stranger.email, other.id)
    assert _ok(await client.get(URL)) == []
    assert (await client.get(f"{URL}/{finding['id']}")).status_code == 404
    assert (
        await client.post(URL, json={"title": "Coba", "report_id": finding["report"]["id"]})
    ).status_code == 422
