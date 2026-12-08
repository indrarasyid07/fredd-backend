"""Dashboards the workspace arranges (roadmap 11.3b, D17): the opening structure and a structure's
widgets, only from the catalogue and only over the structure's own fields."""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.dashboard import layouts
from app.modules.dashboard.schemas import WidgetIn
from app.modules.workspaces.models import Workspace
from tests.api.v1.dashboard.test_form_widgets import _lab
from tests.conftest import add_member, sign_in

BASE = "/api/v1/dashboard"


async def test_save_read_and_reset_a_layout(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    form, _, _ = await _lab(db, organization)
    await sign_in(client, user.email, organization.id)
    url = f"{BASE}/forms/{form.id}/layout"

    assert (await client.get(url)).json()["data"]["widgets"] is None
    widgets = [
        {"type": "form_kpis", "field": "ignored"},
        {"type": "measure", "field": "ph"},
        {"type": "composition", "field": "status"},
        {"type": "form_latest"},
    ]
    saved = await client.put(url, json={"widgets": widgets})
    assert saved.status_code == 200, saved.text
    got = saved.json()["data"]["widgets"]
    assert [(w["type"], w["field"]) for w in got] == [
        ("form_kpis", None),  # keys the type does not use are cleared
        ("measure", "ph"),
        ("composition", "status"),
        ("form_latest", None),
    ]
    dash = (await client.get(f"{BASE}/forms/{form.id}")).json()["data"]
    assert [w["type"] for w in dash["layout"]] == [
        "form_kpis",
        "measure",
        "composition",
        "form_latest",
    ]

    reset = await client.delete(url)
    assert reset.status_code == 200 and reset.json()["data"]["widgets"] is None
    assert (await client.get(f"{BASE}/forms/{form.id}")).json()["data"]["layout"] is None


async def test_widgets_must_fit_the_structure(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    form, _, _ = await _lab(db, organization)
    await sign_in(client, user.email, organization.id)
    url = f"{BASE}/forms/{form.id}/layout"
    cases = [
        ([{"type": "measure", "field": "status"}], "widgets.0.field"),  # not a number
        ([{"type": "composition", "field": "ph"}], "widgets.0.field"),  # not a choice
        ([{"type": "composition", "field": "nope"}], "widgets.0.field"),
        ([{"type": "measure"}], "widgets.0.field"),
        ([{"type": "map"}], "widgets.0"),  # no location field
        ([{"type": "form_kpis"}, {"type": "form_kpis"}], "widgets.1"),
    ]
    for widgets, field in cases:
        r = await client.put(url, json={"widgets": widgets})
        assert r.status_code == 422, (widgets, r.text)
        assert r.json()["errors"][0]["field"] == field
    assert (await client.put(url, json={"widgets": []})).status_code == 422


def test_dropped_fields_leave_the_layout() -> None:
    from app.modules.forms.schemas import FieldDefinition

    fields = [
        FieldDefinition.model_validate(
            {"key": "ph", "type": "number", "label": "pH", "question": "pH?"}
        )
    ]
    by_key = {f.key: f for f in fields}
    assert layouts._fits(WidgetIn(type="measure", field="ph"), by_key)
    assert not layouts._fits(WidgetIn(type="measure", field="gone"), by_key)
    assert not layouts._fits(WidgetIn(type="composition", field="ph"), by_key)


async def test_reviewer_reads_editor_changes_and_tenants_stay_apart(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    form, _, _ = await _lab(db, organization)
    await add_member(db, organization.id, email="rudi@contoh.id", role="reviewer")
    await sign_in(client, "rudi@contoh.id", organization.id)
    assert (await client.get(f"{BASE}/settings")).json()["data"]["default_form_id"] is None
    body = {"widgets": [{"type": "form_kpis"}]}
    assert (await client.put(f"{BASE}/forms/{form.id}/layout", json=body)).status_code == 403
    assert (
        await client.put(f"{BASE}/settings", json={"default_form_id": str(form.id)})
    ).status_code == 403

    await sign_in(client, user.email, organization.id)
    r = await client.put(f"{BASE}/settings", json={"default_form_id": str(form.id)})
    assert r.status_code == 200 and r.json()["data"]["default_form_id"] == str(form.id)
    assert (await client.get(f"{BASE}/settings")).json()["data"]["default_form_id"] == str(form.id)
    cleared = await client.put(f"{BASE}/settings", json={"default_form_id": None})
    assert cleared.json()["data"]["default_form_id"] is None

    other = Workspace(name="Lab Lain", type="organization")
    db.add(other)
    await db.flush()
    await add_member(db, other.id, email="rani@contoh.id", role="admin")
    await sign_in(client, "rani@contoh.id", other.id)
    assert (
        await client.put(f"{BASE}/settings", json={"default_form_id": str(form.id)})
    ).status_code == 404
    assert (await client.put(f"{BASE}/forms/{form.id}/layout", json=body)).status_code == 404
    assert (await client.get(f"{BASE}/forms/{form.id}/layout")).status_code == 404
