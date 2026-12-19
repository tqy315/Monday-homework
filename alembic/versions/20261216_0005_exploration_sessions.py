"""Add exploration sessions with one latest-position snapshot."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261216_0005"
down_revision = "20261216_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exploration_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("city_id", sa.String(length=100), nullable=False),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("current_position", sa.JSON(), nullable=True),
        sa.Column("demo_start_location", sa.JSON(), nullable=True),
        sa.Column("demo_move_step_m", sa.Float(), nullable=False),
        sa.Column("state_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("mode IN ('normal', 'teacher_demo')", name="ck_exploration_sessions_exploration_mode"),
        sa.CheckConstraint(
            "status IN ('awaiting_location', 'active', 'paused', 'ended')",
            name="ck_exploration_sessions_exploration_status",
        ),
        sa.CheckConstraint("state_revision >= 1", name="ck_exploration_sessions_exploration_revision_positive"),
        sa.CheckConstraint("demo_move_step_m > 0", name="ck_exploration_sessions_demo_step_positive"),
        sa.PrimaryKeyConstraint("id", name="pk_exploration_sessions"),
    )
    op.create_index(
        "ix_exploration_sessions_owner_city", "exploration_sessions", ["owner_id", "city_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_exploration_sessions_owner_city", table_name="exploration_sessions")
    op.drop_table("exploration_sessions")
