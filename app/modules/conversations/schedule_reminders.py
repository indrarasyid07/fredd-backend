"""Reminders on a reporting schedule (B-XXX). A structure with `check_every_hours` (scope
"worker") expects a report that often from each active worker on it; when that time runs out
the bot reminds the worker once, and not again until a new report starts the clock over. The
supervisor's side (a `missed_check` finding) is findings/checks.py.

The reminder goes only when it can be acted on: the worker is active, the chat's current topic is
this structure, no draft is open (that has its own reminders, 7.1), no admin has taken over, the
agent is not paused, the organization is outside its quiet hours and within its send budget. A
reminder skipped now is looked at again on the next run.
"""

import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.activity import service as activity
from app.modules.agent import pause as agent_pause
from app.modules.channels import send_limits
from app.modules.channels.models import Channel
from app.modules.conversations import repository
from app.modules.conversations.engine import copy
from app.modules.conversations.models import Conversation, Message
from app.modules.conversations.reminders import outside_quiet_hours
from app.modules.extension_workers import service as workers

logger = logging.getLogger(__name__)

KIND = "schedule"
START = "lapor"  # a start word of reporting.py
BATCH = 200

_DUE = """
with sched as (
    select f.id, f.name, (f.settings->>'check_every_hours')::int as hours
    from forms f
    where f.status = 'active' and jsonb_typeof(f.settings->'check_every_hours') = 'number'
    and coalesce(f.settings->>'check_scope', 'worker') = 'worker'
), due as (
    select c.id as conversation_id, s.name as form_name,
        greatest(min(a.created_at), coalesce(max(r.received_at), min(a.created_at))) as since,
        min(s.hours) as hours
    from sched s
    join form_assignments a on a.form_id = s.id and a.status = 'active'
    join extension_workers w on w.id = a.extension_worker_id and w.status = 'active'
    join conversations c on c.form_id = s.id and c.extension_worker_id = w.id
    left join reports r on r.form_id = s.id and r.extension_worker_id = w.id
        and r.review_status <> 'rejected'
    where c.status in ('idle', 'submitted') and c.taken_over_by_user_id is null
    group by c.id, s.name
)
select d.* from due d
where d.since < cast(:now as timestamptz) - make_interval(hours => d.hours)
and not exists (
    select 1 from activity_events e
    where e.conversation_id = d.conversation_id and e.type = 'reminder_sent'
    and e.details->>'kind' = 'schedule' and e.occurred_at > d.since
)
limit :limit
"""


async def send_due(db: AsyncSession, now: datetime | None = None) -> list[uuid.UUID]:
    """Cron: remind the workers whose scheduled report is overdue; returns the outbound rows."""
    at = now or now_utc()
    rows: list[Any] = list(
        (await db.execute(text(_DUE), {"now": at, "limit": BATCH})).mappings().all()
    )
    to_send: list[uuid.UUID] = []
    for row in rows:
        conversation = await db.get(Conversation, row["conversation_id"])
        if conversation is None:
            continue
        workspace_id = conversation.workspace_id
        if await agent_pause.paused_since(db, workspace_id) is not None:
            continue
        timezone, quiet = await repository.get_reminder_settings(db, workspace_id)
        if outside_quiet_hours(at, timezone, quiet) != at:
            continue
        active = await workers.active_assignment(db, conversation.channel_id, conversation.chat_id)
        if active is None or active.form_id != conversation.form_id:
            continue  # another topic is open: "lapor" would start that one
        if not await send_limits.take_budget(workspace_id):
            continue
        to_send.append(await _remind(db, conversation, row["form_name"], row["hours"]))
    await db.commit()
    return to_send


async def _remind(
    db: AsyncSession, conversation: Conversation, form_name: str, hours: int
) -> uuid.UUID:
    worker = await workers.get_by_id(db, conversation.extension_worker_id)
    body = copy.schedule_reminder(copy.address(worker.name if worker else None), form_name)
    message = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        channel_id=conversation.channel_id,
        chat_id=conversation.chat_id,
        direction="out",
        kind="text",
        body=body,
        payload={
            "buttons": [{"label": copy.REPORT_NOW, "value": START}],
            "ask_location": False,
            "reminder_kind": KIND,
        },
        delivery_status="pending",
    )
    db.add(message)
    await db.flush()
    channel = await db.get(Channel, conversation.channel_id)
    await activity.record(
        db,
        workspace_id=conversation.workspace_id,
        type="reminder_sent",
        status="done",
        channel=channel.type if channel else None,
        extension_worker_id=conversation.extension_worker_id,
        conversation_id=conversation.id,
        details={"form_name": form_name, "kind": KIND, "every_hours": hours},
    )
    return message.id
