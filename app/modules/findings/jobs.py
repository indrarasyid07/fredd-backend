"""Findings jobs (Taskiq). Thin: open a session, call the module."""

from app.core.queue import broker
from app.db import session as db_session
from app.modules.findings import checks


@broker.task(task_name="findings.open_missed_checks", schedule=[{"cron": "*/15 * * * *"}])
async def open_missed_checks_job() -> None:
    """Every 15 minutes: scheduled checks that are overdue open a finding (fitur umum Fase 4)."""
    async with db_session.open_session() as db:
        await checks.open_missed_checks(db)
