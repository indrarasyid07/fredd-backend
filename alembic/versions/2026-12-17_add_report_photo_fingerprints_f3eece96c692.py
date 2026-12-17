"""add report photo fingerprints

Revision ID: f3eece96c692
Revises: b58fcf02fb8d
Create Date: 2026-12-17 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3eece96c692"
down_revision: str | Sequence[str] | None = "b58fcf02fb8d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Each photo's fingerprint, and the earlier report's photo it matches (reports/duplicates.py).
    Photos stored before keep no fingerprint, so they are never matched."""
    op.add_column("report_photos", sa.Column("photo_hash", sa.BigInteger(), nullable=True))
    op.add_column("report_photos", sa.Column("duplicate_of_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("report_photos_duplicate_of_id_fkey"),
        "report_photos",
        "report_photos",
        ["duplicate_of_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("report_photos_duplicate_of_id_fkey"), "report_photos", type_="foreignkey"
    )
    op.drop_column("report_photos", "duplicate_of_id")
    op.drop_column("report_photos", "photo_hash")
