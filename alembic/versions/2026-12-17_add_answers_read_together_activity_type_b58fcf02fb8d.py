"""add answers_read_together activity type

Revision ID: b58fcf02fb8d
Revises: 9e79160a3a3e
Create Date: 2026-12-17 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b58fcf02fb8d"
down_revision: str | Sequence[str] | None = "9e79160a3a3e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """One message answered several fields and the worker confirmed them ("Jawab sekaligus",
    multi-answer-chat.md)."""
    op.drop_constraint(op.f("activity_events_type_check"), "activity_events", type_="check")
    op.create_check_constraint("type", "activity_events", _types(with_read_together=True))


def downgrade() -> None:
    op.execute("delete from activity_events where type = 'answers_read_together'")
    op.drop_constraint(op.f("activity_events_type_check"), "activity_events", type_="check")
    op.create_check_constraint("type", "activity_events", _types(with_read_together=False))


def _types(*, with_read_together: bool) -> str:
    names = [
        "report_received",
        "needs_help",
        "taken_over",
        "released",
        "auto_released",
        "reminder_sent",
        "draft_archived",
        "rule_alert",
        "clarification_asked",
    ]
    if with_read_together:
        names.append("answers_read_together")
    return "type in (" + ", ".join(f"'{n}'" for n in names) + ")"
