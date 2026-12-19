"""Create Trips and immutable, user-confirmed itinerary versions."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261216_0004"
down_revision = "20261216_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create itinerary aggregates, versioned stops, route segments, and audit."""
    op.create_table(
        "trips",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("city_id", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'active', 'completed', 'cancelled')", name=op.f("ck_trips_trip_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trips")),
    )
    op.create_index("ix_trips_owner_id", "trips", ["owner_id"])
    op.create_index("ix_trips_city_id", "trips", ["city_id"])

    op.create_table(
        "itineraries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("trip_id", sa.String(length=36), nullable=False),
        sa.Column("current_version_number", sa.Integer(), nullable=False),
        sa.Column("state_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('active', 'paused', 'archived')", name=op.f("ck_itineraries_itinerary_status")),
        sa.CheckConstraint("current_version_number >= 1", name=op.f("ck_itineraries_current_version_number_positive")),
        sa.ForeignKeyConstraint(["trip_id"], ["trips.id"], name=op.f("fk_itineraries_trip_id_trips"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_itineraries")),
        sa.UniqueConstraint("trip_id", name=op.f("uq_itineraries_trip_id")),
    )

    op.create_table(
        "itinerary_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_id", sa.String(length=36), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("based_on_version_number", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_by", sa.String(length=30), nullable=False),
        sa.Column("change_reason", sa.String(length=1000), nullable=False),
        sa.Column("travel_mode", sa.String(length=20), nullable=False, server_default="walking"),
        sa.Column("time_budget_min", sa.Integer(), nullable=True),
        sa.Column("start_location", sa.JSON(), nullable=True),
        sa.Column("created_reason", sa.String(length=30), nullable=False, server_default="initial_plan"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("version_number >= 1", name=op.f("ck_itinerary_versions_version_number_positive")),
        sa.CheckConstraint("status IN ('active', 'candidate', 'rejected', 'superseded')", name=op.f("ck_itinerary_versions_itinerary_version_status")),
        sa.CheckConstraint("travel_mode IN ('walking', 'cycling', 'driving', 'transit')", name=op.f("ck_itinerary_versions_itinerary_travel_mode")),
        sa.CheckConstraint("time_budget_min IS NULL OR time_budget_min > 0", name=op.f("ck_itinerary_versions_itinerary_time_budget_positive")),
        sa.CheckConstraint("created_reason IN ('initial_plan', 'place_added', 'place_removed', 'preference_changed', 'manual_reorder')", name=op.f("ck_itinerary_versions_itinerary_created_reason")),
        sa.ForeignKeyConstraint(["itinerary_id"], ["itineraries.id"], name=op.f("fk_itinerary_versions_itinerary_id_itineraries"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_itinerary_versions")),
        sa.UniqueConstraint("itinerary_id", "version_number", name="uq_itinerary_version_number"),
    )
    op.create_index("ix_itinerary_versions_itinerary_id", "itinerary_versions", ["itinerary_id"])
    op.create_index(
        "uq_itinerary_one_active_version", "itinerary_versions", ["itinerary_id"], unique=True,
        sqlite_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "uq_itinerary_one_candidate_version", "itinerary_versions", ["itinerary_id"], unique=True,
        sqlite_where=sa.text("status = 'candidate'"),
    )

    op.create_table(
        "itinerary_stops",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_version_id", sa.String(length=36), nullable=False),
        sa.Column("place_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("is_locked", sa.Boolean(), nullable=False),
        sa.Column("original_user_selection", sa.Boolean(), nullable=False),
        sa.Column("selection_source", sa.String(length=20), nullable=False),
        sa.Column("arrival_time_estimate", sa.DateTime(timezone=True), nullable=True),
        sa.Column("visit_duration_estimate_min", sa.Float(), nullable=True),
        sa.Column("route_distance_from_previous_m", sa.Float(), nullable=True),
        sa.Column("route_duration_from_previous_min", sa.Float(), nullable=True),
        sa.Column("added_by", sa.String(length=20), nullable=False, server_default="user"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("sequence_number >= 1", name=op.f("ck_itinerary_stops_stop_sequence_positive")),
        sa.CheckConstraint("status IN ('planned', 'in_progress', 'completed', 'skipped', 'removed')", name=op.f("ck_itinerary_stops_itinerary_stop_status")),
        sa.CheckConstraint("selection_source IN ('user', 'discovery')", name=op.f("ck_itinerary_stops_stop_selection_source")),
        sa.CheckConstraint("NOT original_user_selection OR selection_source = 'user'", name=op.f("ck_itinerary_stops_original_selection_is_user")),
        sa.CheckConstraint("added_by IN ('user', 'agent')", name=op.f("ck_itinerary_stops_stop_added_by")),
        sa.CheckConstraint("visit_duration_estimate_min IS NULL OR visit_duration_estimate_min >= 0", name=op.f("ck_itinerary_stops_visit_duration_nonnegative")),
        sa.CheckConstraint("route_distance_from_previous_m IS NULL OR route_distance_from_previous_m >= 0", name=op.f("ck_itinerary_stops_stop_route_distance_nonnegative")),
        sa.CheckConstraint("route_duration_from_previous_min IS NULL OR route_duration_from_previous_min >= 0", name=op.f("ck_itinerary_stops_stop_route_duration_nonnegative")),
        sa.ForeignKeyConstraint(["itinerary_version_id"], ["itinerary_versions.id"], name=op.f("fk_itinerary_stops_itinerary_version_id_itinerary_versions"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["place_id"], ["places.id"], name=op.f("fk_itinerary_stops_place_id_places"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_itinerary_stops")),
        sa.UniqueConstraint("itinerary_version_id", "sequence_number", name="uq_itinerary_stop_sequence"),
        sa.UniqueConstraint("itinerary_version_id", "place_id", name="uq_itinerary_stop_place"),
        sa.UniqueConstraint("itinerary_version_id", "id", name="uq_itinerary_stop_version_id"),
    )
    op.create_index("ix_itinerary_stops_itinerary_version_id", "itinerary_stops", ["itinerary_version_id"])
    op.create_index(
        "uq_itinerary_one_in_progress_stop", "itinerary_stops", ["itinerary_version_id"], unique=True,
        sqlite_where=sa.text("status = 'in_progress'"),
    )

    op.create_table(
        "route_segments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_version_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("from_stop_id", sa.String(length=36), nullable=False),
        sa.Column("to_stop_id", sa.String(length=36), nullable=False),
        sa.Column("travel_mode", sa.String(length=20), nullable=False),
        sa.Column("distance_m", sa.Float(), nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("geometry", sa.JSON(), nullable=True),
        sa.Column("coordinate_system", sa.String(length=10), nullable=True),
        sa.Column("provider_name", sa.String(length=100), nullable=True),
        sa.Column("is_mock", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("sequence_number >= 1", name=op.f("ck_route_segments_route_segment_sequence_positive")),
        sa.CheckConstraint("distance_m IS NULL OR distance_m >= 0", name=op.f("ck_route_segments_route_distance_nonnegative")),
        sa.CheckConstraint("duration_s IS NULL OR duration_s >= 0", name=op.f("ck_route_segments_route_duration_nonnegative")),
        sa.CheckConstraint("coordinate_system IS NULL OR coordinate_system IN ('WGS84', 'GCJ02', 'BD09')", name=op.f("ck_route_segments_route_coordinate_system")),
        sa.CheckConstraint("(geometry IS NULL) = (coordinate_system IS NULL)", name=op.f("ck_route_segments_route_geometry_has_coordinate_system")),
        sa.ForeignKeyConstraint(["itinerary_version_id"], ["itinerary_versions.id"], name=op.f("fk_route_segments_itinerary_version_id_itinerary_versions"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["itinerary_version_id", "from_stop_id"], ["itinerary_stops.itinerary_version_id", "itinerary_stops.id"], name="fk_route_segment_from_stop_same_version", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["itinerary_version_id", "to_stop_id"], ["itinerary_stops.itinerary_version_id", "itinerary_stops.id"], name="fk_route_segment_to_stop_same_version", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_route_segments")),
        sa.UniqueConstraint("itinerary_version_id", "sequence_number", name="uq_route_segment_sequence"),
    )
    op.create_index("ix_route_segments_itinerary_version_id", "route_segments", ["itinerary_version_id"])

    op.create_table(
        "itinerary_user_confirmations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("expected_revision", sa.Integer(), nullable=False),
        sa.Column("resulting_revision", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("action IN ('accepted', 'rejected', 'undone')", name=op.f("ck_itinerary_user_confirmations_confirmation_action")),
        sa.ForeignKeyConstraint(["itinerary_id"], ["itineraries.id"], name=op.f("fk_itinerary_user_confirmations_itinerary_id_itineraries"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["itinerary_versions.id"], name=op.f("fk_itinerary_user_confirmations_version_id_itinerary_versions"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_itinerary_user_confirmations")),
    )
    op.create_index("ix_itinerary_user_confirmations_itinerary_id", "itinerary_user_confirmations", ["itinerary_id"])

    op.create_table(
        "itinerary_user_place_selections",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("itinerary_id", sa.String(length=36), nullable=False),
        sa.Column("place_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("exploration_id", sa.String(length=36), nullable=True),
        sa.Column("selected_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["itinerary_id"], ["itineraries.id"], name=op.f("fk_itinerary_user_place_selections_itinerary_id_itineraries"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["place_id"], ["places.id"], name=op.f("fk_itinerary_user_place_selections_place_id_places"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_itinerary_user_place_selections")),
        sa.UniqueConstraint("itinerary_id", "place_id", name="uq_itinerary_user_place_selection"),
    )
    op.create_index("ix_itinerary_user_place_selections_itinerary_id", "itinerary_user_place_selections", ["itinerary_id"])


def downgrade() -> None:
    """Remove E1 tables in foreign-key safe order."""
    op.drop_index("ix_itinerary_user_place_selections_itinerary_id", table_name="itinerary_user_place_selections")
    op.drop_table("itinerary_user_place_selections")
    op.drop_index("ix_itinerary_user_confirmations_itinerary_id", table_name="itinerary_user_confirmations")
    op.drop_table("itinerary_user_confirmations")
    op.drop_index("ix_route_segments_itinerary_version_id", table_name="route_segments")
    op.drop_table("route_segments")
    op.drop_index("ix_itinerary_stops_itinerary_version_id", table_name="itinerary_stops")
    op.drop_index("uq_itinerary_one_in_progress_stop", table_name="itinerary_stops")
    op.drop_table("itinerary_stops")
    op.drop_index("ix_itinerary_versions_itinerary_id", table_name="itinerary_versions")
    op.drop_index("uq_itinerary_one_candidate_version", table_name="itinerary_versions")
    op.drop_index("uq_itinerary_one_active_version", table_name="itinerary_versions")
    op.drop_table("itinerary_versions")
    op.drop_table("itineraries")
    op.drop_index("ix_trips_city_id", table_name="trips")
    op.drop_index("ix_trips_owner_id", table_name="trips")
    op.drop_table("trips")
