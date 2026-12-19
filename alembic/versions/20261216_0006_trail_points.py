"""Persist ordered position fixes for each exploration session."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261216_0006"
down_revision = "20261216_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "discovery_session_states",
        sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "trail_points",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("exploration_session_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("coordinate_system", sa.String(length=10), nullable=False),
        sa.Column("position_source", sa.String(length=30), nullable=False),
        sa.Column("is_mock", sa.Boolean(), nullable=False),
        sa.Column("accuracy_m", sa.Float(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_discontinuity", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("sequence_number >= 1", name="ck_trail_points_trail_sequence_positive"),
        sa.CheckConstraint(
            "coordinate_system IN ('WGS84', 'GCJ02', 'BD09')",
            name="ck_trail_points_trail_coordinate_system",
        ),
        sa.CheckConstraint(
            "position_source IN ('device_gps', 'demo_start', 'demo_keyboard', 'demo_reset', 'demo_teleport')",
            name="ck_trail_points_trail_position_source",
        ),
        sa.ForeignKeyConstraint(
            ["exploration_session_id"], ["exploration_sessions.id"],
            name="fk_trail_points_session", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_trail_points"),
        sa.UniqueConstraint("exploration_session_id", "sequence_number", name="uq_trail_session_sequence"),
    )


def downgrade() -> None:
    op.drop_table("trail_points")
    op.drop_column("discovery_session_states", "last_attempted_at")
