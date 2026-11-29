"""add clarification activity type

Revision ID: 3c1d7e9a2b40
Revises: fa8ea284fcb1
Create Date: 2026-11-29 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3c1d7e9a2b40"
down_revision: str | Sequence[str] | None = "fa8ea284fcb1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """An answer asked again, for the "Klarifikasi" filter of Aktivitas Agent."""
    op.drop_constraint(op.f("activity_events_type_check"), "activity_events", type_="check")
    op.create_check_constraint("type", "activity_events", _types(with_clarification=True))


def downgrade() -> None:
    op.execute("delete from activity_events where type = 'clarification_asked'")
    op.drop_constraint(op.f("activity_events_type_check"), "activity_events", type_="check")
    op.create_check_constraint("type", "activity_events", _types(with_clarification=False))


def _types(*, with_clarification: bool) -> str:
    names = [
        "report_received",
        "needs_help",
        "taken_over",
        "released",
        "auto_released",
        "reminder_sent",
        "draft_archived",
        "rule_alert",
    ]
    if with_clarification:
        names.append("clarification_asked")
    return "type in (" + ", ".join(f"'{n}'" for n in names) + ")"
