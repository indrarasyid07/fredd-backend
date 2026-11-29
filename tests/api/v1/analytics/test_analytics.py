"""GET /analytics/{summary,trends,extension-workers} (roadmap 11.3): the period and its comparison
window, the filters, compliance per worker day, the 8-week heatmap,
workspace isolation and input checks."""

from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.analytics import service
from app.modules.analytics.repository import Filters
from app.modules.auth.models import User
from app.modules.extension_workers.models import ExtensionWorker
from app.modules.reference_data import service as reference_data
from app.modules.workspaces.models import Workspace
from tests.api.v1.reference_data.test_reference_data import FEATURES
from tests.api.v1.reports.test_reports import ANSWERS, Topic, _topic
from tests.conftest import add_member, sign_in

# 10:30 in Jakarta on 18 November 2026 (UTC+7).
NOW = datetime(2026, 11, 18, 3, 30, tzinfo=UTC)
JOINED = datetime(2026, 9, 1, tzinfo=UTC)
WEST = {"lat": -11.25, "lng": 100.25, "accuracy_m": 5}  # Kecamatan Utara, Kabupaten Barat
EAST = {"lat": -11.5, "lng": 100.75, "accuracy_m": 5}  # Kabupaten Timur (no district)


def jakarta(month: int, day: int, hour: int = 9) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC) - timedelta(hours=7)


async def _setup(db: AsyncSession, workspace: Workspace) -> Topic:
    topic = await _topic(db, workspace)
    topic.worker.joined_at = JOINED
    await db.flush()
    return topic


async def _report(db: AsyncSession, topic: Topic, at: datetime, **answers: Any) -> None:
    await topic.report(db, {**ANSWERS, **answers}, received_at=at)


def _f(workspace: Workspace, **kw: Any) -> Filters:
    return Filters(workspace_id=workspace.id, **kw)


async def test_period_and_previous_window(db: AsyncSession, organization: Workspace) -> None:
    topic = await _setup(db, organization)
    # 7d = 12–18 Nov; the window before = 5–11 Nov.
    await _report(db, topic, jakarta(11, 12), condition="infected")
    await _report(db, topic, jakarta(11, 18), condition="healthy")
    await _report(db, topic, jakarta(11, 18), condition="attention")
    await _report(db, topic, jakarta(11, 11), condition="infected")
    await _report(db, topic, jakarta(11, 4))  # outside both windows

    s = await service.summary(db, _f(organization), "7d", now=NOW)
    assert (s.start_date.isoformat(), s.end_date.isoformat()) == ("2026-11-12", "2026-11-18")
    k = s.kpis
    assert (k.reports.value, k.reports.previous, k.reports.delta_pct) == (3, 1, 200.0)
    assert (k.incidents.value, k.incidents.percent, k.incidents.previous_percent) == (1, 33, 100)
    assert [(i.key, i.count) for i in s.conditions.items] == [
        ("healthy", 1),
        ("attention", 1),
        ("infected", 1),
    ]
    assert sum(i.percent for i in s.conditions.items) == 100
    assert [(i.key, i.count, i.percent) for i in s.channels.items] == [
        ("whatsapp", 0, 0),
        ("telegram", 3, 100),
    ]
    # Reports made outside a conversation: nothing to say about the bot.
    assert k.automation.percent is None and k.automation.conversations == 0
    assert k.response.median_seconds is None


async def test_compliance_counts_worker_days_since_joining(
    db: AsyncSession, organization: Workspace
) -> None:
    topic = await _setup(db, organization)
    late = ExtensionWorker(
        workspace_id=organization.id,
        name="Siti",
        phone_e164="+6281100000901",
        joined_at=jakarta(11, 17, 8),
    )
    db.add(late)
    await db.flush()
    await _report(db, topic, jakarta(11, 13))
    await _report(db, topic, jakarta(11, 13, 15))  # same day: still one day
    await _report(db, topic, jakarta(11, 18), farmer_name=None)
    await _report(db, Topic(topic.workspace, topic.form, topic.version, late), jakarta(11, 18))

    s = await service.summary(db, _f(organization), "7d", now=NOW)
    # Budi: 2 of 7 days; Siti joined on the 17th: 1 of 2 days → 3 of 9.
    assert s.kpis.compliance.percent == 33

    ranked = await service.extension_workers(db, _f(organization), "7d", now=NOW)
    assert ranked.active_total == 2
    assert [
        (r.name, r.report_days, r.eligible_days, r.compliance_percent) for r in ranked.items
    ] == [
        ("Siti", 1, 2, 50),
        ("Budi", 2, 7, 29),
    ]
    assert ranked.items[1].completeness_percent == 67  # 2 of 3 complete


async def test_filters_by_channel_form_and_region(
    db: AsyncSession, organization: Workspace
) -> None:
    await reference_data.seed_platform_regions(db, FEATURES)
    topic = await _setup(db, organization)
    whatsapp = ExtensionWorker(
        workspace_id=organization.id, name="Siti", phone_e164="+6281100000901", joined_at=JOINED
    )
    db.add(whatsapp)
    await db.flush()
    await _report(db, topic, jakarta(11, 17), location=WEST)
    await _report(db, topic, jakarta(11, 17), location=EAST)
    await _report(
        db,
        Topic(topic.workspace, topic.form, topic.version, whatsapp),
        jakarta(11, 17),
        location=WEST,
    )

    s = await service.summary(db, _f(organization), "7d", now=NOW)
    regions = {r.name: r.id for r in s.regions}
    assert sorted(regions) == ["Kabupaten Barat", "Kabupaten Timur"]

    telegram = await service.summary(db, _f(organization, channel="telegram"), "7d", now=NOW)
    assert telegram.kpis.reports.value == 2
    west = await service.summary(
        db, _f(organization, region_id=regions["Kabupaten Barat"]), "7d", now=NOW
    )
    assert west.kpis.reports.value == 2
    other_form = await service.summary(db, _f(organization, form_id=organization.id), "7d", now=NOW)
    assert other_form.kpis.reports.value == 0

    # The region filter turns the heatmap into the regency's districts.
    t = await service.trends(db, _f(organization, region_id=regions["Kabupaten Barat"]), now=NOW)
    assert t.heatmap.level == "district"
    assert [(r.name, r.total) for r in t.heatmap.rows] == [("Kecamatan Utara", 2)]


async def test_trends_daily_and_heatmap_weeks(db: AsyncSession, organization: Workspace) -> None:
    await reference_data.seed_platform_regions(db, FEATURES)
    topic = await _setup(db, organization)
    await _report(db, topic, jakarta(11, 18), location=WEST, condition="infected")
    await _report(db, topic, jakarta(11, 12), location=WEST, condition="healthy")
    await _report(db, topic, jakarta(11, 11), location=EAST)  # the week before
    await _report(db, topic, jakarta(9, 20), location=EAST)  # more than 8 weeks ago

    t = await service.trends(db, _f(organization), "7d", now=NOW)
    assert len(t.daily) == 7 and t.daily[0].date.isoformat() == "2026-11-12"
    assert [(d.count, d.incidents) for d in t.daily] == [(1, 0), *[(0, 0)] * 5, (1, 1)]
    h = t.heatmap
    assert h.level == "regency" and len(h.weeks) == 8
    assert (h.weeks[0].start.isoformat(), h.weeks[-1].end.isoformat()) == (
        "2026-09-24",
        "2026-11-18",
    )
    assert [(r.name, r.values[-2:], r.total) for r in h.rows] == [
        ("Kabupaten Barat", [0, 2], 2),
        ("Kabupaten Timur", [1, 0], 1),
    ]


async def test_other_workspace_sees_nothing_and_roles(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    topic = await _setup(db, organization)
    await _report(db, topic, datetime.now(UTC) - timedelta(minutes=1))

    assert (await client.get("/api/v1/analytics/summary")).status_code == 401

    other = Workspace(name="Dinas Lain", type="organization")
    db.add(other)
    await db.flush()
    await add_member(db, other.id, email="rani@contoh.id", role="reviewer")
    await sign_in(client, "rani@contoh.id", other.id)
    body = (await client.get("/api/v1/analytics/summary", params={"period": "7d"})).json()
    assert body["success"] and body["errors"] == []
    assert body["data"]["kpis"]["reports"]["value"] == 0
    workers = (await client.get("/api/v1/analytics/extension-workers")).json()["data"]
    assert workers["active_total"] == 0 and workers["items"] == []
    trends = (await client.get("/api/v1/analytics/trends")).json()["data"]
    assert len(trends["daily"]) == 30 and trends["heatmap"]["rows"] == []

    await sign_in(client, user.email, organization.id)
    mine = (await client.get("/api/v1/analytics/summary")).json()["data"]
    assert mine["period"] == "30d" and mine["kpis"]["reports"]["value"] == 1
    ranked = (await client.get("/api/v1/analytics/extension-workers")).json()["data"]
    assert [w["name"] for w in ranked["items"]] == ["Budi"]


async def test_rejects_bad_period_channel_and_limit(
    client: AsyncClient, organization: Workspace, user: User
) -> None:
    await sign_in(client, user.email, organization.id)
    assert (
        await client.get("/api/v1/analytics/summary", params={"period": "1y"})
    ).status_code == 422
    assert (
        await client.get("/api/v1/analytics/trends", params={"channel": "sms"})
    ).status_code == 422
    url = "/api/v1/analytics/extension-workers"
    assert (await client.get(url, params={"limit": 21})).status_code == 422
