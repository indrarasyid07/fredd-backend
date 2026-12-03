"""A workspace's own commodities, farmer groups and units (roadmap 2.9): add, change, delete,
import from CSV; platform rows stay read-only and other workspaces never see the rows."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.auth.models import User
from app.modules.reference_data import service
from app.modules.reference_data.models import ReferenceData
from app.modules.workspaces.models import Workspace
from tests.conftest import add_member, sign_in

URL = "/api/v1/reference-data"


@pytest.fixture
async def rice(db: AsyncSession) -> ReferenceData:
    """A platform commodity, as the reference seed adds."""
    row = ReferenceData(type="commodity", code="rice-test", value="Padi Uji", aliases=["pari uji"])
    db.add(row)
    await db.flush()
    return row


async def _other(db: AsyncSession) -> Workspace:
    ws = Workspace(name="Dinas Lain", type="organization")
    db.add(ws)
    await db.flush()
    await add_member(db, ws.id, email="rani@contoh.id", role="admin")
    return ws


async def test_editor_adds_changes_and_deletes_a_row(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await sign_in(client, user.email, organization.id)
    created = await client.post(
        URL,
        json={"type": "farmer_group", "value": " Tani Makmur ", "aliases": ["Makmur", "makmur"]},
    )
    assert created.status_code == 200, created.text
    item = created.json()["data"]
    assert item["value"] == "Tani Makmur" and item["aliases"] == ["makmur"]
    assert item["source"] == "workspace"

    changed = await client.patch(f"{URL}/{item['id']}", json={"code": "KT-01"})
    assert changed.json()["data"]["code"] == "KT-01"
    listed = (await client.get(URL, params={"type": "farmer_group"})).json()["data"]
    assert [i["value"] for i in listed] == ["Tani Makmur"]

    assert (await client.delete(f"{URL}/{item['id']}")).status_code == 200
    assert (await client.get(URL, params={"type": "farmer_group"})).json()["data"] == []
    actions = await db.scalars(
        select(AuditLog.action).where(AuditLog.workspace_id == organization.id)
    )
    assert set(actions) >= {
        "reference_data.created",
        "reference_data.updated",
        "reference_data.deleted",
    }


async def test_duplicates_and_platform_rows_are_refused(
    client: AsyncClient, organization: Workspace, user: User, rice: ReferenceData
) -> None:
    await sign_in(client, user.email, organization.id)
    dup = await client.post(URL, json={"type": "commodity", "value": "padi uji"})
    assert dup.status_code == 409
    assert dup.json()["errors"][0] == {
        "code": "reference_item_duplicate",
        "message": "Nama atau kode ini sudah ada di data rujukan.",
        "field": "value",
    }
    edit = await client.patch(f"{URL}/{rice.id}", json={"aliases": ["gabah"]})
    assert edit.status_code == 403
    assert edit.json()["errors"][0]["code"] == "reference_item_read_only"
    assert (await client.delete(f"{URL}/{rice.id}")).status_code == 403
    region = await client.post(URL, json={"type": "region", "value": "Kampung Baru"})
    assert region.status_code == 422


async def test_rows_stay_in_their_workspace(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    other = await _other(db)
    await sign_in(client, "rani@contoh.id", other.id)
    theirs = (await client.post(URL, json={"type": "unit", "value": "bata"})).json()["data"]

    await sign_in(client, user.email, organization.id)
    assert (await client.get(URL, params={"type": "unit", "q": "bata"})).json()["data"] == []
    assert (await client.patch(f"{URL}/{theirs['id']}", json={"value": "x"})).status_code == 404
    assert (await client.delete(f"{URL}/{theirs['id']}")).status_code == 404
    # The same name is free in this workspace.
    assert (await client.post(URL, json={"type": "unit", "value": "bata"})).status_code == 200


async def test_reviewer_reads_but_cannot_change(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    await add_member(db, organization.id, email="peninjau@contoh.id", role="reviewer")
    await sign_in(client, "peninjau@contoh.id", organization.id)
    assert (await client.get(f"{URL}/summary")).status_code == 200
    response = await client.post(URL, json={"type": "unit", "value": "bata"})
    assert response.status_code == 403
    imported = await client.post(f"{URL}/import", json={"type": "unit", "csv": "nama\nbata\n"})
    assert imported.status_code == 403


async def test_summary_counts_platform_and_own_rows(
    client: AsyncClient, organization: Workspace, user: User, rice: ReferenceData
) -> None:
    await sign_in(client, user.email, organization.id)
    before = (await client.get(f"{URL}/summary")).json()["data"]["counts"]
    await client.post(URL, json={"type": "commodity", "value": "Kopi Uji"})
    after = {c["type"]: c for c in (await client.get(f"{URL}/summary")).json()["data"]["counts"]}
    assert [c["type"] for c in before] == ["region", "commodity", "farmer_group", "unit"]
    assert after["commodity"]["workspace"] == 1
    assert after["commodity"]["platform"] >= 1


async def test_import_adds_and_updates_rows(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    await sign_in(client, user.email, organization.id)
    await client.post(URL, json={"type": "commodity", "value": "Kopi Uji", "code": "KOM-1"})
    text = "﻿Nama;Kode;Alias\nKopi Arabika Uji;KOM-1;arabika|kopi gunung\nTeh Uji;;teh\n\n"
    response = await client.post(f"{URL}/import", json={"type": "commodity", "csv": text})
    assert response.status_code == 200, response.text
    assert response.json()["data"] == {"created": 1, "updated": 1}
    rows = {
        r.value: r
        for r in await db.scalars(
            select(ReferenceData).where(ReferenceData.workspace_id == organization.id)
        )
    }
    assert set(rows) == {"Kopi Arabika Uji", "Teh Uji"}
    assert rows["Kopi Arabika Uji"].aliases == ["arabika", "kopi gunung"]


async def test_import_reports_every_bad_row_and_saves_nothing(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User, rice: ReferenceData
) -> None:
    await sign_in(client, user.email, organization.id)
    text = "nama,kode\nKopi Uji,K1\n,K2\nKopi Uji,K3\nPadi Uji,\n" + "x" * 201 + ",\n"
    response = await client.post(f"{URL}/import", json={"type": "commodity", "csv": text})
    assert response.status_code == 422
    errors = [(e["field"], e["code"]) for e in response.json()["errors"]]
    assert errors == [
        ("rows.2.nama", "reference_row_value_missing"),
        ("rows.3.nama", "reference_row_duplicate"),
        ("rows.4.nama", "reference_row_platform"),
        ("rows.5.nama", "reference_row_value_too_long"),
    ]
    own = await db.scalars(
        select(ReferenceData).where(ReferenceData.workspace_id == organization.id)
    )
    assert list(own) == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("kode\nK1\n", "minimal `nama`"),
        ("nama\n\n", "tidak berisi baris"),
    ],
)
async def test_unreadable_import_is_one_error(
    client: AsyncClient, organization: Workspace, user: User, text: str, message: str
) -> None:
    await sign_in(client, user.email, organization.id)
    response = await client.post(f"{URL}/import", json={"type": "unit", "csv": text})
    assert response.status_code == 422
    (error,) = response.json()["errors"]
    assert error["code"] == "reference_import_invalid" and error["field"] == "csv"
    assert message in error["message"]


async def test_own_units_reach_the_chat_engine(
    db: AsyncSession, organization: Workspace, user: User
) -> None:
    db.add(
        ReferenceData(
            workspace_id=organization.id, type="unit", code="bata", value="Bata", aliases=["bt"]
        )
    )
    await db.flush()
    words = await service.unit_aliases(db, organization.id)
    assert words["bata"] == "bata" and words["bt"] == "bata"
    other = await _other(db)
    assert "bt" not in await service.unit_aliases(db, other.id)


async def test_a_unit_without_code_matches_by_name(
    db: AsyncSession, organization: Workspace
) -> None:
    """A field with unit "Bata" accepts "3 bt" once the workspace added Bata with alias bt."""
    from app.modules.conversations.engine.machine import _unit_code
    from app.modules.conversations.engine.parsers import parse_number

    db.add(ReferenceData(workspace_id=organization.id, type="unit", value="Bata", aliases=["bt"]))
    await db.flush()
    parsed = parse_number("3 bt", units=await service.unit_aliases(db, organization.id))
    assert parsed is not None and parsed.unit == _unit_code("Bata")
