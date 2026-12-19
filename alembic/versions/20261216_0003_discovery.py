"""Create discovery batches, session state, and user-visible discovery status."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261216_0003"
down_revision = "20261216_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "place_discovery_batches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("exploration_id", sa.String(length=36), nullable=False),
        sa.Column("center_longitude", sa.Float(), nullable=False),
        sa.Column("center_latitude", sa.Float(), nullable=False),
        sa.Column("coordinate_system", sa.String(length=10), nullable=False),
        sa.Column("search_radius_m", sa.Integer(), nullable=False),
        sa.Column("provider_name", sa.String(length=100), nullable=False),
        sa.Column("position_source", sa.String(length=30), nullable=False),
        sa.Column("is_mock", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("searched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_place_discovery_batches")),
    )
    op.create_index("ix_place_discovery_batches_exploration_id", "place_discovery_batches", ["exploration_id"], unique=False)
    op.create_table(
        "place_discoveries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("exploration_id", sa.String(length=36), nullable=False),
        sa.Column("discovery_batch_id", sa.String(length=36), nullable=False),
        sa.Column("place_id", sa.String(length=36), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("discovery_longitude", sa.Float(), nullable=False),
        sa.Column("discovery_latitude", sa.Float(), nullable=False),
        sa.Column("coordinate_system", sa.String(length=10), nullable=False),
        sa.Column("search_radius_m", sa.Integer(), nullable=False),
        sa.Column("discovery_source", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="discovered"),
        sa.Column("is_new_to_user", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["discovery_batch_id"], ["place_discovery_batches.id"], name=op.f("fk_place_discoveries_discovery_batch_id_place_discovery_batches"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["place_id"], ["places.id"], name=op.f("fk_place_discoveries_place_id_places"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_place_discoveries")),
        sa.UniqueConstraint("exploration_id", "place_id", name="uq_place_discoveries_exploration_place"),
    )
    op.create_index("ix_place_discoveries_exploration_id", "place_discoveries", ["exploration_id"], unique=False)
    op.create_table(
        "discovery_session_states",
        sa.Column("exploration_id", sa.String(length=36), nullable=False),
        sa.Column("last_search_longitude", sa.Float(), nullable=True),
        sa.Column("last_search_latitude", sa.Float(), nullable=True),
        sa.Column("coordinate_system", sa.String(length=10), nullable=True),
        sa.Column("last_searched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("exploration_id", name=op.f("pk_discovery_session_states")),
    )


def downgrade() -> None:
    op.drop_table("discovery_session_states")
    op.drop_index("ix_place_discoveries_exploration_id", table_name="place_discoveries")
    op.drop_table("place_discoveries")
    op.drop_index("ix_place_discovery_batches_exploration_id", table_name="place_discovery_batches")
    op.drop_table("place_discovery_batches")
