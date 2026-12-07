"""GET /analytics/pilot: completion, time to first report, weekly retention, drop-off by field,
the default start, workspace isolation and access."""

from datetime import UTC, date, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.activity.models import ActivityEvent
from app.modules.analytics import pilot
from app.modules.auth.models import User
from app.modules.channels.models import Channel
from app.modules.conversations.models import Conversation
from app.modules.extension_workers.models import ExtensionWorker, FormAssignment
from app.modules.reports import service as reports
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import ANSWERS, DEFINITION, Topic, _topic
from tests.conftest import sign_in

URL = "/api/v1/analytics/pilot"


def jakarta(month: int, day: int, hour: int = 9) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC) - timedelta(hours=7)


# Pilot starts Monday 2 November 2026 (Jakarta); now is day 16, in week 3.
NOW = jakarta(11, 17, 10)


async def _join(db: AsyncSession, topic: Topic, worker: ExtensionWorker, at: datetime) -> None:
    db.add(
        FormAssignment(
            workspace_id=topic.workspace.id,
            extension_worker_id=worker.id,
            form_id=topic.form.id,
            created_at=at,
        )
    )
    await db.flush()


async def _worker(db: AsyncSession, topic: Topic, name: str, tg: str) -> ExtensionWorker:
    worker = ExtensionWorker(workspace_id=topic.workspace.id, name=name, telegram_user_id=tg)
    db.add(worker)
    await db.flush()
    return worker


async def _report(db: AsyncSession, topic: Topic, worker: ExtensionWorker, at: datetime) -> None:
    await reports.create_report(
        db,
        workspace_id=topic.workspace.id,
        form_id=topic.form.id,
        form_version_id=topic.version.id,
        definition=DEFINITION,
        extension_worker_id=worker.id,
        conversation_id=None,
        answers=ANSWERS,
        received_at=at,
    )


async def _conversation(
    db: AsyncSession, topic: Topic, worker: ExtensionWorker, channel: Channel
) -> Conversation:
    conversation = Conversation(
        workspace_id=topic.workspace.id,
        extension_worker_id=worker.id,
        form_id=topic.form.id,
        channel_id=channel.id,
        chat_id=str(worker.telegram_user_id),
    )
    db.add(conversation)
    await db.flush()
    return conversation


async def _archived(db: AsyncSession, conversation: Conversation, at: datetime, step: str) -> None:
    db.add(
        ActivityEvent(
            workspace_id=conversation.workspace_id,
            occurred_at=at,
            extension_worker_id=conversation.extension_worker_id,
            conversation_id=conversation.id,
            type="draft_archived",
            status="done",
            details={"form_name": "Survei Tanaman", "answered": 2, "step": step},
        )
    )
    await db.flush()


async def _pilot(db: AsyncSession, workspace: Workspace) -> Topic:
    topic = await _topic(db, workspace)
    siti = await _worker(db, topic, "Siti", "8")
    agus = await _worker(db, topic, "Agus", "9")
    await _join(db, topic, topic.worker, jakarta(11, 2, 8))  # Budi: first report after 2 h
    await _join(db, topic, siti, jakarta(11, 3, 8))  # Siti: first report after 1 day
    await _join(db, topic, agus, jakarta(11, 10, 8))  # Agus: joins in week 2, never reports
    await _report(db, topic, topic.worker, jakarta(11, 2, 10))
    await _report(db, topic, topic.worker, jakarta(11, 16, 10))  # week 3
    await _report(db, topic, siti, jakarta(11, 4, 8))
    await _report(db, topic, siti, jakarta(11, 11, 8))  # week 2
    channel = Channel(type="telegram", display_name="Fluctuz", bot_username="FluctuzBot")
    db.add(channel)
    await db.flush()
    agus_chat = await _conversation(db, topic, agus, channel)
    siti_chat = await _conversation(db, topic, siti, channel)
    await _archived(db, agus_chat, jakarta(11, 12), "luas_lahan")
    await _archived(db, siti_chat, jakarta(11, 13), "luas_lahan")
    await _archived(db, agus_chat, jakarta(11, 14), "foto_lahan")
    await _archived(db, agus_chat, jakarta(10, 20), "foto_lahan")  # before the pilot
    return topic


async def test_pilot_results(db: AsyncSession, organization: Workspace) -> None:
    topic = await _pilot(db, organization)
    r = await pilot.results(db, organization.id, topic.form.id, now=NOW)

    assert r.start == date(2026, 11, 2)  # the day the first worker joined
    assert (r.joined, r.reporting, r.reports, r.abandoned) == (3, 2, 4, 3)
    assert r.completion_percent == 57  # 4 / (4 + 3)
    assert r.median_minutes_to_first_report == (120 + 24 * 60) // 2
    assert [(w.week, w.joined, w.reporting, w.percent) for w in r.weeks] == [
        (1, 2, 2, 100),
        (2, 3, 1, 33),
        (3, 3, 1, 33),
    ]
    assert r.weeks[1].start == date(2026, 11, 9)
    assert [(d.field_key, d.drafts) for d in r.drop_off] == [("luas_lahan", 2), ("foto_lahan", 1)]


async def test_a_later_start_ignores_what_came_before(
    db: AsyncSession, organization: Workspace
) -> None:
    topic = await _pilot(db, organization)
    r = await pilot.results(db, organization.id, topic.form.id, start=date(2026, 11, 9), now=NOW)
    assert (r.reports, r.abandoned, len(r.weeks)) == (2, 3, 2)


async def test_an_empty_pilot(db: AsyncSession, organization: Workspace) -> None:
    topic = await _topic(db, organization)
    r = await pilot.results(db, organization.id, topic.form.id, now=NOW)
    assert (r.joined, r.reports, r.completion_percent, r.median_minutes_to_first_report) == (
        0,
        0,
        None,
        None,
    )
    assert [(w.joined, w.percent) for w in r.weeks] == [(0, None)]


async def test_endpoint_and_isolation(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    topic = await _pilot(db, organization)
    await db.commit()
    await sign_in(client, user.email, organization.id)
    body = (await client.get(URL, params={"form_id": str(topic.form.id)})).json()
    assert body["success"] and body["data"]["form_name"] == "Survei Tanaman"
    assert body["data"]["joined"] == 3

    other = Workspace(name="Lain", type="organization")
    db.add(other)
    await db.flush()
    theirs = await _topic(db, other, worker_name="Rudi")
    await db.commit()
    response = await client.get(URL, params={"form_id": str(theirs.form.id)})
    assert response.status_code == 404


async def test_needs_a_session(client: AsyncClient) -> None:
    response = await client.get(URL, params={"form_id": "00000000-0000-0000-0000-000000000000"})
    assert response.status_code == 401
