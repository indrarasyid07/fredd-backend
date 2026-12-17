"""add ai calls

Revision ID: a50025237376
Revises: f3eece96c692
Create Date: 2026-12-17 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a50025237376"
down_revision: str | Sequence[str] | None = "f3eece96c692"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JOBS = ("answer", "sentence", "photo_read", "explain", "reply_check", "speech", "photo_check")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} in (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    """The AI call log (ai/calls.py): one row per model call, with its usage, cost and result."""
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("report_id", sa.Uuid(), nullable=True),
        sa.Column("origin", sa.String(length=8), nullable=False),
        sa.Column("job", sa.String(length=16), nullable=False),
        sa.Column("endpoint", sa.String(length=100), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("prompt_version", sa.String(length=12), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("error", sa.String(length=200), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("audio_tokens", sa.Integer(), nullable=True),
        sa.Column("audio_seconds", sa.Float(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column(
            "fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "outcomes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(_in("job", _JOBS), name=op.f("ai_calls_job_check")),
        sa.CheckConstraint(
            _in("origin", ("chat", "test", "job")), name=op.f("ai_calls_origin_check")
        ),
        sa.CheckConstraint(
            _in("status", ("ok", "refused", "invalid", "failed")),
            name=op.f("ai_calls_status_check"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("ai_calls_conversation_id_fkey"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["report_id"], ["reports.id"], name=op.f("ai_calls_report_id_fkey"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("ai_calls_workspace_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("ai_calls_pkey")),
    )
    op.create_index("ai_calls_conversation_idx", "ai_calls", ["conversation_id"])
    op.create_index("ai_calls_usage_idx", "ai_calls", ["workspace_id", "occurred_at"])
    op.create_index(op.f("ai_calls_workspace_id_idx"), "ai_calls", ["workspace_id"])


def downgrade() -> None:
    op.drop_table("ai_calls")
