"""GET /events (roadmap 6.1): events reach only their workspace, only after the commit, and a
dashboard that reconnects with Last-Event-ID gets what it missed, without duplicates."""

import json
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis
from app.modules.auth.models import User
from app.modules.events import service as events
from app.modules.workspaces.models import Workspace
from tests.api.v1.reports.test_reports import _topic
from tests.conftest import add_member, sign_in

URL = "/api/v1/events"


@pytest.fixture(autouse=True)
def _short_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    # A stream ends after one short wait, so a test reads it to the end.
    monkeypatch.setattr(events, "STREAM_SECONDS", 0.05)
    monkeypatch.setattr(events, "BLOCK_MS", 20)


async def _never() -> bool:
    return False


async def _read(stream: AsyncIterator[str]) -> list[tuple[str, str, dict[str, object]]]:
    """(id, type, data) of each event; heartbeats and the retry line left out."""
    out = []
    async for chunk in stream:
        if chunk.startswith("id: "):
            lines = dict(line.split(": ", 1) for line in chunk.strip().splitlines())
            out.append((lines["id"], lines["event"], json.loads(lines["data"])))
    return out


async def test_events_are_published_after_the_commit_only(
    db: AsyncSession, organization: Workspace
) -> None:
    events.emit(db, organization.id, "report.updated", {"id": "rolled-back"})
    await db.rollback()
    events.emit(db, organization.id, "report.updated", {"id": "kept"})
    await db.commit()
    await events.flush()

    stored: list[tuple[str, dict[str, str]]] = await redis.xrange(events.key(organization.id))  # type: ignore[assignment]
    assert [json.loads(fields["data"])["id"] for _, fields in stored] == ["kept"]


async def test_new_report_is_announced_without_its_contents(
    db: AsyncSession, organization: Workspace
) -> None:
    topic = await _topic(db, organization)
    report = await topic.report(db)
    await db.commit()
    await events.flush()

    seen = await _read(events.stream(organization.id, "0-0", _never))
    types = [t for _, t, _ in seen]
    assert types == ["report.created", "worker.activity"]
    created = seen[0][2]
    assert created["id"] == str(report.id) and created["code"] == report.code
    assert set(created) == {
        "id", "code", "form_id", "region_id", "condition", "lat", "lng", "received_at",
        "needs_review",
    }  # fmt: skip


async def test_reconnect_replays_what_was_missed_once(
    db: AsyncSession, organization: Workspace
) -> None:
    for n in range(3):
        await events.publish([(organization.id, "report.updated", {"n": n})])
    first, *_ = await _read(events.stream(organization.id, "0-0", _never))

    replay = await _read(events.stream(organization.id, first[0], _never))
    assert [data["n"] for _, _, data in replay] == [1, 2]
    # Without Last-Event-ID (or with a made up one) only new events come.
    assert await _read(events.stream(organization.id, None, _never)) == []
    assert await _read(events.stream(organization.id, "abc", _never)) == []


async def test_other_workspaces_events_never_arrive(
    db: AsyncSession, organization: Workspace
) -> None:
    other = uuid.uuid4()
    await events.publish([(other, "report.created", {"id": "theirs"})])
    await events.publish([(organization.id, "report.created", {"id": "ours"})])
    seen = await _read(events.stream(organization.id, "0-0", _never))
    assert [data["id"] for _, _, data in seen] == ["ours"]


async def test_stream_sends_retry_and_heartbeat(organization: Workspace) -> None:
    chunks = [c async for c in events.stream(organization.id, None, _never)]
    assert chunks[0] == f"retry: {events.RETRY_MS}\n\n"
    assert ": ping\n\n" in chunks


async def test_endpoint_streams_the_active_workspace(
    client: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    reviewer = await add_member(db, organization.id, email="rina@contoh.id", role="reviewer")
    await db.commit()
    await events.publish([(organization.id, "export.ready", {"id": "e1", "status": "done"})])
    stored: list[tuple[str, dict[str, str]]] = await redis.xrange(events.key(organization.id))  # type: ignore[assignment]
    entry_id = stored[0][0]
    await sign_in(client, reviewer.email, organization.id)

    response = await client.get(URL, headers={"Last-Event-ID": "0-0"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert f"id: {entry_id}\nevent: export.ready\n" in response.text


async def test_endpoint_needs_a_signed_in_member(client: AsyncClient, user: User) -> None:
    assert (await client.get(URL)).status_code == 401


async def test_workspace_comes_from_the_query_and_must_be_a_membership(
    client: AsyncClient, db: AsyncSession, organization: Workspace, user: User
) -> None:
    """EventSource cannot send headers: the workspace may come as `?workspace_id=`, checked
    against the user's memberships like the header."""
    stranger = Workspace(name="Dinas Lain", type="organization")
    db.add(stranger)
    await db.commit()
    await sign_in(client, user.email, organization.id)
    client.headers.pop("X-Workspace-Id", None)
    await events.publish([(organization.id, "export.ready", {"id": "e1", "status": "done"})])

    ours = await client.get(URL, params={"workspace_id": str(organization.id)},
                            headers={"Last-Event-ID": "0-0"})  # fmt: skip
    assert ours.status_code == 200 and "export.ready" in ours.text
    theirs = await client.get(URL, params={"workspace_id": str(stranger.id)})
    assert theirs.status_code in (403, 404)


async def test_report_events_drop_the_cached_dashboard_summary(organization: Workspace) -> None:
    key = f"dashboard:summary:{organization.id}:today"
    await redis.set(key, "{}")
    await events.publish([(organization.id, "report.created", {"id": "r1"})])
    assert await redis.get(key) is None
