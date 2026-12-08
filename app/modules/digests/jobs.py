from app.core.queue import broker
from app.db import session as db_session
from app.modules.digests import service


@broker.task(task_name="digests.send_due", schedule=[{"cron": "5 * * * *"}])
async def send_digests_job() -> None:
    """Every hour: the daily summary emails that are due (B-XXX)."""
    async with db_session.open_session() as db:
        await service.send_due(db)
