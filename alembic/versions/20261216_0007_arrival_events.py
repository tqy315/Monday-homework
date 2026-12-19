"""Link exploration sessions to itineraries and persist processed arrivals."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261216_0007"
down_revision = "20261216_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("exploration_sessions", recreate="always") as batch:
        batch.add_column(sa.Column("itinerary_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_exploration_sessions_itinerary_id_itineraries",
            "itineraries", ["itinerary_id"], ["id"], ondelete="SET NULL",
        )
        batch.create_index("ix_exploration_sessions_itinerary_id", ["itinerary_id"])

    with op.batch_alter_table("itinerary_versions", recreate="always") as batch:
        batch.drop_constraint(op.f("ck_itinerary_versions_itinerary_created_reason"), type_="check")
        batch.create_check_constraint(
            op.f("ck_itinerary_versions_itinerary_created_reason"),
            "created_reason IN ('initial_plan', 'place_added', 'place_removed', 'preference_changed', 'manual_reorder', 'route_updated')",
        )

    op.create_table(
        "arrival_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("exploration_session_id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_version_id", sa.String(length=36), nullable=False),
        sa.Column("place_id", sa.String(length=36), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("distance_m", sa.Float(), nullable=True),
        sa.Column("geofence_radius_m", sa.Integer(), nullable=False),
        sa.Column("position_captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("source IN ('device_gps', 'demo_manual')", name="ck_arrival_events_arrival_source"),
        sa.CheckConstraint("status IN ('processed')", name="ck_arrival_events_arrival_status"),
        sa.CheckConstraint("distance_m IS NULL OR distance_m >= 0", name="ck_arrival_events_arrival_distance_nonnegative"),
        sa.ForeignKeyConstraint(
            ["exploration_session_id"], ["exploration_sessions.id"],
            name="fk_arrival_events_exploration_session_id_exploration_sessions", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["itinerary_id"], ["itineraries.id"],
            name="fk_arrival_events_itinerary_id_itineraries", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["itinerary_version_id"], ["itinerary_versions.id"],
            name="fk_arrival_events_itinerary_version_id_itinerary_versions", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["place_id"], ["places.id"],
            name="fk_arrival_events_place_id_places", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_arrival_events"),
        sa.UniqueConstraint("exploration_session_id", "place_id", name="uq_arrival_session_place"),
    )
    op.create_index(
        "ix_arrival_events_itinerary_created", "arrival_events", ["itinerary_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_arrival_events_itinerary_created", table_name="arrival_events")
    op.drop_table("arrival_events")
    with op.batch_alter_table("itinerary_versions", recreate="always") as batch:
        batch.drop_constraint(op.f("ck_itinerary_versions_itinerary_created_reason"), type_="check")
        batch.create_check_constraint(
            op.f("ck_itinerary_versions_itinerary_created_reason"),
            "created_reason IN ('initial_plan', 'place_added', 'place_removed', 'preference_changed', 'manual_reorder')",
        )
    with op.batch_alter_table("exploration_sessions", recreate="always") as batch:
        batch.drop_index("ix_exploration_sessions_itinerary_id")
        batch.drop_constraint("fk_exploration_sessions_itinerary_id_itineraries", type_="foreignkey")
        batch.drop_column("itinerary_id")
