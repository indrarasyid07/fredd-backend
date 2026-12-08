"""Deleting an organization's field data on request (B-XXX; "Data Anda").

An admin asks (typing the organization's name); the deletion runs `GRACE` later unless an admin
cancels it first, so a mistake or a departing admin cannot wipe data on the spot. What goes:
reports (with photos, values, approvals, corrections, assignments), chat messages and their
media, findings, activity events, export files and webhook deliveries; conversations are emptied.
What stays: the organization, its members, structures, workers, subjects and settings, so the
organization can keep working or leave. Every admin gets an email when it is scheduled and when
it is done; both are in the audit log.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.config import settings
from app.core.storage import get_storage
from app.core.time import now_utc
from app.modules.audit import service as audit
from app.modules.data_deletion.errors import (
    DeletionAlreadyScheduled,
    DeletionNameMismatch,
    DeletionNotScheduled,
    DeletionPersonalWorkspace,
)
from app.modules.data_deletion.models import DataDeletionRequest
from app.modules.data_deletion.schemas import (
    DataDeletionOut,
    DataDeletionStateOut,
    DeletionCountsOut,
)
from app.modules.workspaces.models import Workspace
from app.modules.workspaces.service import ActiveMember

logger = logging.getLogger(__name__)

GRACE = timedelta(days=7)
BATCH = 20

_COUNTS = """
select
    (select count(*) from reports where workspace_id = :ws) as reports,
    (select count(*) from report_photos p join reports r on r.id = p.report_id
        where r.workspace_id = :ws) as photos,
    (select count(*) from messages where workspace_id = :ws) as messages,
    (select count(*) from findings where workspace_id = :ws) as findings,
    (select count(*) from report_exports where workspace_id = :ws
        and object_key is not null) as exports
"""

_FILES = """
select p.object_key as key from report_photos p join reports r on r.id = p.report_id
    where r.workspace_id = :ws
union all
select p.thumb_key from report_photos p join reports r on r.id = p.report_id
    where r.workspace_id = :ws and p.thumb_key is not null
union all
select media_key from messages where workspace_id = :ws and media_key is not null
union all
select object_key from report_exports where workspace_id = :ws and object_key is not null
"""

# Children first where nothing cascades; reports take their photos, values, approvals,
# corrections and assignments with them.
_DELETE = (
    "delete from webhook_deliveries where workspace_id = :ws",
    "delete from findings where workspace_id = :ws",
    "delete from activity_events where workspace_id = :ws",
    "delete from report_exports where workspace_id = :ws",
    "delete from reports where workspace_id = :ws",
    "delete from messages where workspace_id = :ws",
    """update conversations set status = 'idle', step = null, state = '{}'::jsonb,
        failed_attempts = 0, next_reminder_at = null, taken_over_by_user_id = null,
        taken_over_at = null
        where workspace_id = :ws""",
)

_ADMIN_EMAILS = """
select u.email from members m join users u on u.id = m.user_id
where m.workspace_id = :ws and m.role = 'admin' and m.approved_at is not null
"""


async def _counts(db: AsyncSession, workspace_id: uuid.UUID) -> DeletionCountsOut:
    row = (await db.execute(text(_COUNTS), {"ws": workspace_id})).mappings().one()
    return DeletionCountsOut(**{k: int(v) for k, v in row.items()})


def _out(r: DataDeletionRequest) -> DataDeletionOut:
    return DataDeletionOut(
        id=r.id,
        status=r.status,  # type: ignore[arg-type]  # checked by the table
        requested_at=r.created_at,
        run_at=r.run_at,
        cancelled_at=r.cancelled_at,
        completed_at=r.completed_at,
        counts=DeletionCountsOut(**r.counts),
    )


async def _scheduled(db: AsyncSession, workspace_id: uuid.UUID) -> DataDeletionRequest | None:
    return await db.scalar(
        select(DataDeletionRequest).where(
            DataDeletionRequest.workspace_id == workspace_id,
            DataDeletionRequest.status == "scheduled",
        )
    )


async def get_state(db: AsyncSession, member: ActiveMember) -> DataDeletionStateOut:
    current = await _scheduled(db, member.workspace_id) or await db.scalar(
        select(DataDeletionRequest)
        .where(DataDeletionRequest.workspace_id == member.workspace_id)
        .order_by(DataDeletionRequest.created_at.desc())
        .limit(1)
    )
    return DataDeletionStateOut(
        current=_out(current) if current else None,
        preview=await _counts(db, member.workspace_id),
        grace_days=GRACE.days,
    )


async def _admins(db: AsyncSession, workspace_id: uuid.UUID) -> list[str]:
    return [r[0] for r in (await db.execute(text(_ADMIN_EMAILS), {"ws": workspace_id})).all()]


def _day(at: datetime) -> str:
    return at.strftime("%d-%m-%Y %H.%M UTC")


async def _notify(db: AsyncSession, workspace_id: uuid.UUID, email: mail.Email) -> None:
    for to in await _admins(db, workspace_id):
        try:
            await mail.send(to, email)
        except Exception:  # the deletion stands; the audit log has it
            logger.warning("deletion email to an admin of %s failed", workspace_id, exc_info=True)


async def request_deletion(
    db: AsyncSession, member: ActiveMember, confirm_name: str
) -> DataDeletionOut:
    workspace = await db.get(Workspace, member.workspace_id)
    assert workspace is not None
    if workspace.type != "organization":
        raise DeletionPersonalWorkspace()
    if confirm_name.strip() != workspace.name.strip():
        raise DeletionNameMismatch(field="confirm_name")
    if await _scheduled(db, workspace.id) is not None:
        raise DeletionAlreadyScheduled()
    now = now_utc()
    row = DataDeletionRequest(
        workspace_id=workspace.id,
        requested_by_user_id=member.member.user_id,
        run_at=now + GRACE,
        counts=(await _counts(db, workspace.id)).model_dump(),
    )
    db.add(row)
    await db.flush()
    await audit.record(
        db,
        workspace_id=workspace.id,
        actor_user_id=member.member.user_id,
        action="data.deletion_requested",
        target=str(row.id),
        details={"run_at": row.run_at.isoformat()},
    )
    await db.commit()
    await db.refresh(row)
    await _notify(
        db,
        workspace.id,
        mail.Email(
            subject="Penghapusan data organisasi dijadwalkan",
            paragraphs=[
                f"Penghapusan data lapangan {workspace.name} dijadwalkan pada {_day(row.run_at)}.",
                "Yang dihapus: laporan beserta foto, pesan chat, temuan, aktivitas, dan berkas"
                " ekspor. Organisasi, anggota, struktur data, dan penyuluh tetap ada.",
                "Unduh data yang masih dibutuhkan sebelum tanggal itu. Administrator dapat"
                " membatalkan penghapusan di Pengaturan sampai waktunya tiba.",
            ],
            button_label="Buka pengaturan",
            button_url=f"{settings.app_base_url.rstrip('/')}/app/settings/security#s-exp",
        ),
    )
    return _out(row)


async def cancel_deletion(db: AsyncSession, member: ActiveMember) -> DataDeletionOut:
    row = await _scheduled(db, member.workspace_id)
    if row is None:
        raise DeletionNotScheduled()
    row.status = "cancelled"
    row.cancelled_at = now_utc()
    row.cancelled_by_user_id = member.member.user_id
    await audit.record(
        db,
        workspace_id=member.workspace_id,
        actor_user_id=member.member.user_id,
        action="data.deletion_cancelled",
        target=str(row.id),
    )
    await db.commit()
    await db.refresh(row)
    return _out(row)


async def _purge(db: AsyncSession, workspace_id: uuid.UUID) -> tuple[DeletionCountsOut, list[str]]:
    counts = await _counts(db, workspace_id)
    keys = [r[0] for r in (await db.execute(text(_FILES), {"ws": workspace_id})).all() if r[0]]
    for sql in _DELETE:
        await db.execute(text(sql), {"ws": workspace_id})
    return counts, keys


async def run_due(db: AsyncSession, now: datetime | None = None) -> int:
    """Cron: carry out the deletions whose time has come. Returns how many ran."""
    at = now or now_utc()
    rows = list(
        await db.scalars(
            select(DataDeletionRequest)
            .where(DataDeletionRequest.status == "scheduled", DataDeletionRequest.run_at <= at)
            .order_by(DataDeletionRequest.run_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    done = 0
    for row in rows:
        counts, keys = await _purge(db, row.workspace_id)
        row.status, row.completed_at, row.counts = "done", at, counts.model_dump()
        await audit.record(
            db,
            workspace_id=row.workspace_id,
            actor_user_id=None,
            action="data.deletion_done",
            target=str(row.id),
            details=counts.model_dump(),
        )
        await db.commit()
        await _delete_files(keys)
        workspace = await db.get(Workspace, row.workspace_id)
        await _notify(
            db, row.workspace_id, _done_email(workspace.name if workspace else "", counts)
        )
        done += 1
    return done


async def _delete_files(keys: list[str]) -> None:
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # a file left behind is logged; the rows are gone already
            logger.warning("could not delete %s", key, exc_info=True)


def _done_email(name: str, c: DeletionCountsOut) -> mail.Email:
    parts: list[Any] = [
        f"{c.reports} laporan",
        f"{c.photos} foto",
        f"{c.messages} pesan",
        f"{c.findings} temuan",
        f"{c.exports} berkas ekspor",
    ]
    return mail.Email(
        subject="Penghapusan data organisasi selesai",
        paragraphs=[
            f"Data lapangan {name} sudah dihapus: {', '.join(parts)}.",
            "Email ini adalah konfirmasi tertulis penghapusan. Organisasi, anggota, struktur data,"
            " dan penyuluh tetap ada.",
        ],
    )
