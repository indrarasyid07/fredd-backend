"""add report photo thumb key

Revision ID: 3b7e5d1a9c42
Revises: 66cc7fa125dc
Create Date: 2026-12-03 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3b7e5d1a9c42"
down_revision: str | Sequence[str] | None = "66cc7fa125dc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("report_photos", sa.Column("thumb_key", sa.String(length=300), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("report_photos", "thumb_key")
