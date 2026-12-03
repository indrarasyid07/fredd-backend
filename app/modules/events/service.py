"""Realtime events for the dashboard (roadmap 6.1, dashboard.md "Event realtime (SSE)").

Writers call `emit(db, workspace_id, type, data)` inside their transaction. The events are only
published once that transaction commits (a rolled back report never shows up), to a Redis
Stream per workspace: `XADD events:{workspace_id} MAXLEN ~ 1000`. Unlike pub/sub a stream keeps
the last events, so a dashboard that reconnects with `Last-Event-ID` gets what it missed
(B-047). Events are small: ids and a few values, never report contents or names.

Publishing is best effort: Redis being down must not fail the chat or the request that already
committed. Dashboards also reload on their own, so a lost event only delays an update.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, cast

from redis.asyncio import Redis
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.redis import redis
from app.modules.dashboard import service as dashboard

logger = logging.getLogger(__name__)

KEEP = 1000  # events kept per workspace (approximate trim)
REPLAY = 100  # at most this many missed events are sent again on reconnect
BLOCK_MS = 20_000  # one wait for new events; a heartbeat follows an empty one
# A stream ends after this, and the browser reconnects (EventSource does it on its own): the
# session and role are checked again, so a signed out user stops receiving events.
STREAM_SECONDS = 15 * 60
RETRY_MS = 3000

_PENDING = "events.pending"
_Entry = tuple[str, dict[str, str]]
_tasks: set[asyncio.Task[None]] = set()

# XREAD BLOCK holds its connection for up to BLOCK_MS: a client of its own, with a socket timeout
# above that (the shared client gives up after 2 seconds).
_reader = Redis.from_url(
    settings.redis_url, socket_connect_timeout=2, socket_timeout=30, decode_responses=True
)


def key(workspace_id: uuid.UUID) -> str:
    return f"events:{workspace_id}"


def emit(db: AsyncSession, workspace_id: uuid.UUID, type: str, data: dict[str, Any]) -> None:
    """Publish `type` to the workspace's dashboards once `db` commits."""
    db.info.setdefault(_PENDING, []).append((workspace_id, type, data))


async def publish(events: list[tuple[uuid.UUID, str, dict[str, Any]]]) -> None:
    # A dashboard reloads on these: drop its cached summary first, or it would read the old one
    # for up to 15 seconds.
    for workspace_id in {ws for ws, type, _ in events if type.startswith("report.")}:
        await dashboard.forget(workspace_id)
    for workspace_id, type, data in events:
        try:
            await redis.xadd(
                key(workspace_id),
                {"type": type, "data": json.dumps(data, default=str)},
                maxlen=KEEP,
                approximate=True,
            )
        except Exception:  # see the module docstring
            logger.warning("event %s not published", type, exc_info=True)


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    pending = session.info.pop(_PENDING, None)
    if not pending:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # a synchronous session (scripts): nothing listens there
        return
    task = loop.create_task(publish(pending))
    _tasks.add(task)  # keep a reference until it is done
    task.add_done_callback(_tasks.discard)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)


async def flush() -> None:
    """Wait for events still being published (tests, shutdown)."""
    if _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def _line(entry_id: str, fields: dict[str, str]) -> str:
    return f"id: {entry_id}\nevent: {fields['type']}\ndata: {fields['data']}\n\n"


async def stream(
    workspace_id: uuid.UUID,
    last_event_id: str | None,
    disconnected: Callable[[], Awaitable[bool]],
) -> AsyncIterator[str]:
    """The SSE text for one dashboard: missed events after `last_event_id`, then new ones, with a
    comment line as heartbeat while nothing happens. Only this workspace's stream is read."""
    stream_key = key(workspace_id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STREAM_SECONDS
    yield f"retry: {RETRY_MS}\n\n"

    position = "0-0"
    if last_event_id and _valid_id(last_event_id):
        missed = cast(
            list[_Entry],
            await _reader.xrange(stream_key, min=f"({last_event_id}", count=REPLAY),
        )
        for entry_id, fields in missed:
            yield _line(entry_id, fields)
            position = entry_id
        if not missed:
            position = last_event_id
    else:
        newest = cast(list[_Entry], await _reader.xrevrange(stream_key, count=1))
        position = newest[0][0] if newest else "0-0"

    while loop.time() < deadline and not await disconnected():
        wait = int(min(BLOCK_MS, max((deadline - loop.time()) * 1000, 1)))
        found = cast(
            list[tuple[str, list[_Entry]]],
            await _reader.xread({stream_key: position}, count=REPLAY, block=wait),
        )
        if not found:
            yield ": ping\n\n"
            continue
        for _, entries in found:
            for entry_id, fields in entries:
                yield _line(entry_id, fields)
                position = entry_id


def _valid_id(value: str) -> bool:
    """A stream id ("1733200000000-0"); anything else replays nothing."""
    ms, _, seq = value.partition("-")
    return ms.isdigit() and seq.isdigit() and len(value) <= 40
