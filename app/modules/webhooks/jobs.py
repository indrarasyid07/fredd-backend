"""Webhook jobs (Taskiq). Thin: open a session, call the module."""

from app.core.queue import broker
from app.db import session as db_session
from app.modules.webhooks import delivery


@broker.task(task_name="webhooks.deliver_due", schedule=[{"cron": "* * * * *"}])
async def deliver_due_job() -> None:
    """Every minute: send due webhook deliveries and retry failed ones (fitur umum Fase 6)."""
    async with db_session.open_session() as db:
        await delivery.deliver_due(db)
