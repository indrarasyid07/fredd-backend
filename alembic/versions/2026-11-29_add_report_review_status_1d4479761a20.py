"""add report review status

Revision ID: 1d4479761a20
Revises: fa8673b070ed
Create Date: 2026-11-29 10:09:51.047068

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1d4479761a20"
down_revision: str | Sequence[str] | None = "fa8673b070ed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Review queue (roadmap 5.3): a status per report and who rejected it, and why."""
    op.add_column(
        "reports",
        sa.Column(
            "review_status", sa.String(length=16), server_default="auto_approved", nullable=False
        ),
    )
    op.add_column("reports", sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("reports", sa.Column("rejected_by_user_id", sa.Uuid(), nullable=True))
    op.add_column("reports", sa.Column("rejection_reason", sa.String(length=500), nullable=True))
    # Existing reports: verified (Voice Lab) = approved, waiting for review = needs_review.
    op.execute(
        "update reports set review_status = case"
        " when verified_at is not null then 'approved'"
        " when needs_review then 'needs_review'"
        " else 'auto_approved' end"
    )
    op.create_check_constraint(
        op.f("reports_review_status_check"),
        "reports",
        "review_status in ('auto_approved', 'needs_review', 're_requested', 'approved',"
        " 'rejected')",
    )
    op.create_index(
        "ix_reports_workspace_review_received",
        "reports",
        ["workspace_id", "review_status", sa.literal_column("received_at desc")],
        unique=False,
    )
    op.create_foreign_key(
        op.f("reports_rejected_by_user_id_fkey"),
        "reports",
        "users",
        ["rejected_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("reports_rejected_by_user_id_fkey"), "reports", type_="foreignkey")
    op.drop_index("ix_reports_workspace_review_received", table_name="reports")
    op.drop_constraint(op.f("reports_review_status_check"), "reports", type_="check")
    op.drop_column("reports", "rejection_reason")
    op.drop_column("reports", "rejected_by_user_id")
    op.drop_column("reports", "rejected_at")
    op.drop_column("reports", "review_status")
