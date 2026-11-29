"""Aktivitas Agent's numbers (roadmap 6.2): today so far in the workspace's time zone, against
yesterday up to the same time. Definitions (B-XXX):

- conversations: conversations a worker wrote in today, with their workers;
- reports: non-rejected reports made in a chat today;
- automation: of today's conversations, the share no admin took over today;
- needs help: conversations waiting for an admin now; urgent after three failed answers or an
  urgent rule;
- response: median seconds from a worker's message to the bot's next message, under 5 minutes;
- per hour: conversations a worker wrote in, and those an admin wrote in;
- tasks: today's bot messages by what they do (`messages.payload.purpose`, reminders apart);
- channels: the channel rows plus the bot health check's last snapshot.
"""

import datetime as dt
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.activity import service as activity
from app.modules.agent import stats_repository as repository
from app.modules.agent.stats_schemas import (
    AgentChannelOut,
    AgentChannelsOut,
    AgentHourOut,
    AgentKpisOut,
    AgentNeedsHelpOut,
    AgentResponseOut,
    AgentShareOut,
    AgentStatsOut,
    AgentTask,
    AgentTaskOut,
    AgentTasksOut,
    CountDeltaOut,
)
from app.modules.conversations import health
from app.modules.dashboard.service import delta_pct, largest_remainder
from app.modules.workspaces import service as workspaces

TASKS: tuple[AgentTask, ...] = ("collect", "remind", "clarify", "escalate", "other")
CHANNELS = ("whatsapp", "telegram")


def _percent(part: int, whole: int) -> int | None:
    return round(part * 100 / whole) if whole else None


async def _needs_help(db: AsyncSession, workspace_id: uuid.UUID) -> AgentNeedsHelpOut:
    ids = await repository.needs_help_ids(db, workspace_id)
    helps = await activity.latest_help(db, workspace_id, ids)
    urgent = sum(
        1
        for e in helps.values()
        if e.details.get("reason") == "failed_attempts" or e.details.get("priority") == "urgent"
    )
    return AgentNeedsHelpOut(value=len(ids), urgent=urgent)


def _channel_status(kind: str, stored: str | None, problems: list[str]) -> AgentChannelOut:
    if stored is None:
        return AgentChannelOut(type=kind, status="not_connected")  # type: ignore[arg-type]
    if stored == "disabled":
        return AgentChannelOut(type=kind, status="disabled")  # type: ignore[arg-type]
    # Telegram's own checks name Telegram; the worker and the send queue affect every channel.
    mine = [
        p
        for p in problems
        if kind == "telegram" or not p.lower().startswith(("telegram", "getwebhookinfo"))
    ]
    return AgentChannelOut(type=kind, status="problem" if mine else "connected")  # type: ignore[arg-type]


async def stats(
    db: AsyncSession, workspace_id: uuid.UUID, *, now: dt.datetime | None = None
) -> AgentStatsOut:
    tz_name = await workspaces.get_timezone_name(db, workspace_id)
    tz = ZoneInfo(tz_name)
    end = now or now_utc()
    local_now = end.astimezone(tz)
    start = dt.datetime.combine(local_now.date(), dt.time.min, tz)
    before_start, before_end = start - dt.timedelta(days=1), end - dt.timedelta(days=1)

    total, workers, taken = await repository.conversations(db, workspace_id, start, end)
    before, _, before_taken = await repository.conversations(
        db, workspace_id, before_start, before_end
    )
    hours = await repository.per_hour(db, workspace_id, tz_name, start, end)
    tasks = await repository.per_task(db, workspace_id, start, end)
    counts = [tasks.get(k, 0) for k in TASKS]
    pending, failed = await repository.outgoing(db, workspace_id, start, end)
    stored = await repository.channels(db, workspace_id)
    snapshot = await health.latest_snapshot()
    problems = list(snapshot.get("problems", [])) if snapshot else []
    checked = snapshot.get("checked_at") if snapshot else None

    return AgentStatsOut(
        as_of=local_now,
        timezone=tz_name,
        date=local_now.date(),
        kpis=AgentKpisOut(
            conversations=CountDeltaOut(
                value=total, previous=before, delta_pct=delta_pct(total, before)
            ),
            active_workers=workers,
            reports=await repository.chat_reports(db, workspace_id, start, end),
            automation=AgentShareOut(
                percent=_percent(total - taken, total),
                previous_percent=_percent(before - before_taken, before),
            ),
            needs_help=await _needs_help(db, workspace_id),
            response=AgentResponseOut(
                median_seconds=await repository.median_reply_seconds(db, workspace_id, start, end),
                previous_median_seconds=await repository.median_reply_seconds(
                    db, workspace_id, before_start, before_end
                ),
            ),
        ),
        hourly=[
            AgentHourOut(
                hour=h, conversations=hours.get(h, (0, 0))[0], taken_over=hours.get(h, (0, 0))[1]
            )
            for h in range(local_now.hour + 1)
        ],
        tasks=AgentTasksOut(
            total=sum(counts),
            items=[
                AgentTaskOut(key=k, count=n, percent=p)
                for k, n, p in zip(TASKS, counts, largest_remainder(counts), strict=True)
            ],
        ),
        channels=AgentChannelsOut(
            items=[_channel_status(k, stored.get(k), problems) for k in CHANNELS],
            pending=pending,
            failed_today=failed,
            checked_at=dt.datetime.fromisoformat(checked) if isinstance(checked, str) else None,
        ),
    )
