"""Ringkasan harian (B-XXX): members who opt in get one email each morning (SEND_HOUR, the
workspace's time zone) about the day before: reports, "Terserang" reports, reports still waiting
for review, findings opened and still open, and workers who missed their schedule. Numbers only,
no names or answers: an email leaves the platform. Only approved members are emailed.
"""

import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.config import settings
from app.core.time import now_utc
from app.modules.digests.models import DigestSubscription
from app.modules.digests.schemas import DigestNumbers, DigestOut
from app.modules.workspaces.service import ActiveMember

logger = logging.getLogger(__name__)

SEND_HOUR = 7

_NUMBERS = """
select
    (select count(*) from reports where workspace_id = :ws and review_status <> 'rejected'
        and received_at >= :start and received_at < :end) as reports,
    (select count(*) from reports where workspace_id = :ws and review_status <> 'rejected'
        and condition = 'infected' and received_at >= :start and received_at < :end) as infected,
    (select count(*) from reports where workspace_id = :ws
        and review_status in ('needs_review', 're_requested')) as to_review,
    (select count(*) from findings where workspace_id = :ws
        and created_at >= :start and created_at < :end) as findings_opened,
    (select count(*) from findings where workspace_id = :ws
        and status in ('open', 'in_progress')) as findings_open,
    (select count(*) from findings where workspace_id = :ws
        and status in ('open', 'in_progress') and source = 'missed_check') as missed_checks_open
"""

_DUE = """
select s.id, s.workspace_id, w.name as workspace_name,
    coalesce(w.timezone, 'Asia/Jakarta') as tz, u.email
from digest_subscriptions s
join workspaces w on w.id = s.workspace_id
join members m on m.workspace_id = s.workspace_id and m.user_id = s.user_id
    and m.approved_at is not null
join users u on u.id = s.user_id
"""


async def get(db: AsyncSession, member: ActiveMember) -> DigestOut:
    row = await _row(db, member)
    return DigestOut(subscribed=row is not None, hour=SEND_HOUR)


async def _row(db: AsyncSession, member: ActiveMember) -> DigestSubscription | None:
    return await db.scalar(
        select(DigestSubscription).where(
            DigestSubscription.workspace_id == member.workspace_id,
            DigestSubscription.user_id == member.member.user_id,
        )
    )


async def set_subscribed(db: AsyncSession, member: ActiveMember, subscribed: bool) -> DigestOut:
    row = await _row(db, member)
    if subscribed and row is None:
        db.add(DigestSubscription(workspace_id=member.workspace_id, user_id=member.member.user_id))
    elif not subscribed and row is not None:
        await db.delete(row)
    await db.commit()
    return DigestOut(subscribed=subscribed, hour=SEND_HOUR)


async def numbers(
    db: AsyncSession, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> DigestNumbers:
    row = (
        (await db.execute(text(_NUMBERS), {"ws": workspace_id, "start": start, "end": end}))
        .mappings()
        .one()
    )
    return DigestNumbers(**{k: int(v) for k, v in row.items()})


def _email(name: str, day: date, n: DigestNumbers) -> mail.Email:
    lines = [
        f"{n.reports} laporan masuk, {n.infected} di antaranya berkondisi Terserang.",
        f"{n.findings_opened} temuan baru; {n.findings_open} temuan masih terbuka"
        f" ({n.missed_checks_open} karena penyuluh terlambat melapor sesuai jadwal).",
        f"{n.to_review} laporan menunggu ditinjau.",
    ]
    return mail.Email(
        subject=f"Ringkasan {name} · {day.strftime('%d-%m-%Y')}",
        paragraphs=[f"Ringkasan {name} untuk {day.strftime('%d-%m-%Y')}:", *lines],
        button_label="Buka dashboard",
        button_url=f"{settings.app_base_url.rstrip('/')}/app",
        notes=["Berhenti menerima ringkasan ini lewat Laporan & Analitik di Fluctuz."],
    )


async def send_due(db: AsyncSession, now: datetime | None = None) -> int:
    """Cron (hourly): the summary of yesterday for every subscriber whose workspace has reached
    SEND_HOUR today and who has not had it yet. Returns how many were sent."""
    at = now or now_utc()
    rows: list[Any] = list((await db.execute(text(_DUE))).mappings().all())
    cache: dict[tuple[uuid.UUID, date], DigestNumbers] = {}
    sent = 0
    for r in rows:
        tz = ZoneInfo(r["tz"])
        local = at.astimezone(tz)
        if local.hour < SEND_HOUR:
            continue
        day = local.date() - timedelta(days=1)
        sub = await db.get(DigestSubscription, r["id"])
        if sub is None or (sub.last_sent_for is not None and sub.last_sent_for >= day):
            continue
        key = (r["workspace_id"], day)
        if key not in cache:
            start = datetime.combine(day, time(0), tz)
            cache[key] = await numbers(db, r["workspace_id"], start, start + timedelta(days=1))
        sub.last_sent_for = day
        await db.commit()
        await mail.send(r["email"], _email(r["workspace_name"], day, cache[key]))
        sent += 1
    return sent
