from app.core.queue import broker
from app.db import session as db_session
from app.modules.data_deletion import service


@broker.task(task_name="data_deletion.run_due", schedule=[{"cron": "*/30 * * * *"}])
async def run_due_deletions_job() -> None:
    """Every 30 minutes: deletions whose grace period is over (B-XXX)."""
    async with db_session.open_session() as db:
        await service.run_due(db)
