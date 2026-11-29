"""add form template fields

Revision ID: fa8ea284fcb1
Revises: 1d4479761a20
Create Date: 2026-11-29 10:46:08.159134

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "fa8ea284fcb1"
down_revision: str | Sequence[str] | None = "1d4479761a20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Templates carry their starter fields; the wizard no longer guesses them from text."""
    op.add_column(
        "form_templates",
        sa.Column(
            "fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("form_templates", sa.Column("chip_field", sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column("form_templates", "chip_field")
    op.drop_column("form_templates", "fields")
