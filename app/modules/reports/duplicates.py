"""Photos reused from an earlier report: the cheapest check that a visit really happened.

Each photo is fingerprinted when it arrives (app/core/images.py). When a report is created, each
of its photos is compared with every earlier photo of the same organization, from any worker
and any structure: fingerprints at most `PHOTO_DUPLICATE_DISTANCE` bits apart are the same photo,
even after Telegram recompressed or resized it. The closest earlier photo is kept on the new one
(`report_photos.duplicate_of_id`), and the report waits for review with the reason
"duplicate_photo:<earlier report code>". No model is called, and nothing leaves the database.

Photos within one report are not compared with each other, and photos stored before
fingerprints existed have none, so they are never matched.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.reports.models import Report, ReportPhoto

REASON = "duplicate_photo"
# A report reusing many photos is told by its first few: the reviewer opens them anyway.
MAX_REASONS = 3

_CLOSEST = text("""
select p.id, r.code
from report_photos p
join reports r on r.id = p.report_id
where r.workspace_id = :workspace_id
  and p.report_id <> :report_id
  and p.photo_hash is not null
  and bit_count(cast(p.photo_hash # :hash as bit(64))) <= :distance
order by bit_count(cast(p.photo_hash # :hash as bit(64))), r.received_at
limit 1
""")


def to_signed(fingerprint: str) -> int:
    """16 hex digits as the signed 64-bit number Postgres keeps (bigint)."""
    value = int(fingerprint, 16)
    return value - (1 << 64) if value >= 1 << 63 else value


@dataclass(frozen=True)
class Match:
    photo: ReportPhoto
    earlier_photo_id: uuid.UUID
    earlier_code: str


async def find(db: AsyncSession, report: Report, photos: Sequence[ReportPhoto]) -> list[Match]:
    """The closest earlier photo of the organization for each of the report's photos that has
    one within `PHOTO_DUPLICATE_DISTANCE` bits."""
    if settings.photo_duplicate_distance < 0:
        return []
    matches: list[Match] = []
    for photo in photos:
        if photo.photo_hash is None:
            continue
        row = (
            await db.execute(
                _CLOSEST,
                {
                    "workspace_id": report.workspace_id,
                    "report_id": report.id,
                    "hash": photo.photo_hash,
                    "distance": settings.photo_duplicate_distance,
                },
            )
        ).first()
        if row is not None:
            matches.append(Match(photo, row[0], row[1]))
    return matches


async def flag(db: AsyncSession, report: Report, photos: Sequence[ReportPhoto]) -> None:
    """Link each reused photo to the earlier one and send the report to review."""
    matches = await find(db, report, photos)
    if not matches:
        return
    codes: list[str] = []
    for match in matches:
        match.photo.duplicate_of_id = match.earlier_photo_id
        if match.earlier_code not in codes:
            codes.append(match.earlier_code)
    # First: a reused photo says more about the report than any other reason.
    reasons = [f"{REASON}:{code}" for code in codes[:MAX_REASONS]]
    report.review_reasons = [*reasons, *report.review_reasons]
    report.needs_review = True
    report.review_status = "needs_review"
