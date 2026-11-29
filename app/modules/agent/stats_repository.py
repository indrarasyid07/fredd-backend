"""Counts behind Aktivitas Agent's numbers (read only, one workspace). A bot message is an
outgoing message that no admin wrote; its task is `payload.purpose`, or `remind` for a draft
reminder."""

import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_TASK = (
    "case when m.payload ? 'reminder' then 'remind' "
    "else coalesce(m.payload->>'purpose', 'other') end"
)


async def conversations(
    db: AsyncSession, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> tuple[int, int, int]:
    """(conversations a worker wrote in, their workers, those an admin took over in the window)."""
    row = await db.execute(
        text(
            "with active as (select distinct m.conversation_id as id from messages m "
            "  where m.workspace_id = :ws and m.direction = 'in' and m.conversation_id is not null"
            "  and m.created_at >= :start and m.created_at < :end) "
            "select count(*), count(distinct c.extension_worker_id), "
            "count(*) filter (where exists (select 1 from activity_events e "
            "  where e.workspace_id = :ws and e.conversation_id = a.id and e.type = 'taken_over'"
            "  and e.occurred_at >= :start and e.occurred_at < :end)) "
            "from active a join conversations c on c.id = a.id and c.workspace_id = :ws"
        ),
        {"ws": workspace_id, "start": start, "end": end},
    )
    total, workers, taken = row.one()
    return int(total), int(workers), int(taken)


async def chat_reports(
    db: AsyncSession, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> int:
    """Non-rejected reports made in a chat in the window."""
    value = await db.scalar(
        text(
            "select count(*) from reports where workspace_id = :ws "
            "and conversation_id is not null and review_status <> 'rejected' "
            "and received_at >= :start and received_at < :end"
        ),
        {"ws": workspace_id, "start": start, "end": end},
    )
    return int(value or 0)


async def median_reply_seconds(
    db: AsyncSession, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> float | None:
    """Median seconds from a worker's message to the bot's next message, among replies within 5
    minutes (as /analytics)."""
    value = await db.scalar(
        text(
            "select percentile_cont(0.5) within group ("
            "  order by extract(epoch from o.created_at - i.created_at)) "
            "from messages i "
            "join lateral (select m.created_at from messages m "
            "  where m.conversation_id = i.conversation_id and m.direction = 'out' "
            "  and not m.payload ? 'admin_user_id' "
            "  and m.created_at >= i.created_at order by m.created_at limit 1) o on true "
            "where i.workspace_id = :ws and i.direction = 'in' and i.conversation_id is not null "
            "and i.created_at >= :start and i.created_at < :end "
            "and o.created_at - i.created_at < interval '5 minutes'"
        ),
        {"ws": workspace_id, "start": start, "end": end},
    )
    return None if value is None else float(value)


async def per_hour(
    db: AsyncSession, workspace_id: uuid.UUID, tz: str, start: datetime, end: datetime
) -> dict[int, tuple[int, int]]:
    """Per local hour: (conversations a worker wrote in, conversations an admin wrote in)."""
    rows = await db.execute(
        text(
            "select extract(hour from m.created_at at time zone :tz)::int as hour, "
            "count(distinct m.conversation_id) filter (where m.direction = 'in'), "
            "count(distinct m.conversation_id) filter ("
            "  where m.direction = 'out' and m.payload ? 'admin_user_id') "
            "from messages m where m.workspace_id = :ws and m.conversation_id is not null "
            "and m.created_at >= :start and m.created_at < :end group by hour"
        ),
        {"ws": workspace_id, "tz": tz, "start": start, "end": end},
    )
    return {int(hour): (int(n), int(taken)) for hour, n, taken in rows.all()}


async def per_task(
    db: AsyncSession, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> dict[str, int]:
    rows = await db.execute(
        text(
            f"select {_TASK} as task, count(*) from messages m "
            "where m.workspace_id = :ws and m.direction = 'out' "
            "and not m.payload ? 'admin_user_id' "
            "and m.created_at >= :start and m.created_at < :end group by task"
        ),
        {"ws": workspace_id, "start": start, "end": end},
    )
    return {task: int(n) for task, n in rows.all()}


async def outgoing(
    db: AsyncSession, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> tuple[int, int]:
    """(messages waiting to be sent now, sends that gave up in the window)."""
    row = await db.execute(
        text(
            "select count(*) filter (where delivery_status = 'pending'), "
            "count(*) filter (where delivery_status = 'failed' and retry_at is null "
            "  and created_at >= :start and created_at < :end) "
            "from messages where workspace_id = :ws and direction = 'out' "
            "and (delivery_status = 'pending' or created_at >= :start)"
        ),
        {"ws": workspace_id, "start": start, "end": end},
    )
    pending, failed = row.one()
    return int(pending), int(failed)


async def channels(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, str]:
    """Status per channel type of the channels this workspace's workers can use (the shared bot
    or its own)."""
    rows = await db.execute(
        text(
            "select type, bool_or(status = 'active') from channels "
            "where workspace_id is null or workspace_id = :ws group by type"
        ),
        {"ws": workspace_id},
    )
    return {kind: "active" if active else "disabled" for kind, active in rows.all()}


async def needs_help_ids(db: AsyncSession, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await db.execute(
        text("select id from conversations where workspace_id = :ws and status = 'needs_help'"),
        {"ws": workspace_id},
    )
    return [r[0] for r in rows.all()]
