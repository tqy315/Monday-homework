"""Versioned trip and itinerary storage with explicit user decisions."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Index,
    JSON,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from city_quest.db.models.base import Base


class Trip(Base):
    """A user's city exploration container."""

    __tablename__ = "trips"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'active', 'completed', 'cancelled')", name="trip_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    city_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class Itinerary(Base):
    """Aggregate pointer to the current immutable itinerary version."""

    __tablename__ = "itineraries"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'paused', 'archived')", name="itinerary_status"),
        CheckConstraint("current_version_number >= 1", name="current_version_number_positive"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    trip_id: Mapped[str] = mapped_column(String(36), ForeignKey("trips.id", ondelete="RESTRICT"), nullable=False, unique=True)
    current_version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    state_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ItineraryVersion(Base):
    """Immutable ordered snapshot, either a candidate or accepted history."""

    __tablename__ = "itinerary_versions"
    __table_args__ = (
        UniqueConstraint("itinerary_id", "version_number", name="uq_itinerary_version_number"),
        CheckConstraint("version_number >= 1", name="version_number_positive"),
        CheckConstraint("status IN ('active', 'candidate', 'rejected', 'superseded')", name="itinerary_version_status"),
        CheckConstraint("travel_mode IN ('walking', 'cycling', 'driving', 'transit', 'mixed')", name="itinerary_travel_mode"),
        CheckConstraint("time_budget_min IS NULL OR time_budget_min > 0", name="itinerary_time_budget_positive"),
        CheckConstraint("created_reason IN ('initial_plan', 'place_added', 'place_removed', 'preference_changed', 'manual_reorder', 'route_updated')", name="itinerary_created_reason"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    itinerary_id: Mapped[str] = mapped_column(String(36), ForeignKey("itineraries.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    based_on_version_number: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_by: Mapped[str] = mapped_column(String(30), nullable=False)
    change_reason: Mapped[str] = mapped_column(String(1_000), nullable=False, default="")
    travel_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="walking")
    time_budget_min: Mapped[int | None] = mapped_column(Integer)
    start_location: Mapped[dict | None] = mapped_column(JSON)
    created_reason: Mapped[str] = mapped_column(String(30), nullable=False, default="initial_plan")
    planning_request: Mapped[dict | None] = mapped_column(JSON)
    daily_plan: Mapped[list[dict] | None] = mapped_column(JSON)
    # Retained for Alembic metadata and historical rows. Runtime code ignores it.
    legacy_budget_summary: Mapped[dict | None] = mapped_column("budget_summary", JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


Index(
    "uq_itinerary_one_active_version",
    ItineraryVersion.itinerary_id,
    unique=True,
    sqlite_where=ItineraryVersion.status == "active",
)
Index(
    "uq_itinerary_one_candidate_version",
    ItineraryVersion.itinerary_id,
    unique=True,
    sqlite_where=ItineraryVersion.status == "candidate",
)
class ItineraryStop(Base):
    """One place and its user protection/progress state within a version."""

    __tablename__ = "itinerary_stops"
    __table_args__ = (
        UniqueConstraint("itinerary_version_id", "sequence_number", name="uq_itinerary_stop_sequence"),
        UniqueConstraint("itinerary_version_id", "place_id", name="uq_itinerary_stop_place"),
        UniqueConstraint("itinerary_version_id", "id", name="uq_itinerary_stop_version_id"),
        CheckConstraint("sequence_number >= 1", name="stop_sequence_positive"),
        CheckConstraint("status IN ('planned', 'in_progress', 'completed', 'skipped', 'removed')", name="itinerary_stop_status"),
        CheckConstraint("selection_source IN ('user', 'discovery', 'agent')", name="stop_selection_source"),
        CheckConstraint("NOT original_user_selection OR selection_source = 'user'", name="original_selection_is_user"),
        CheckConstraint("added_by IN ('user', 'agent')", name="stop_added_by"),
        CheckConstraint("visit_duration_estimate_min IS NULL OR visit_duration_estimate_min >= 0", name="visit_duration_nonnegative"),
        CheckConstraint("route_distance_from_previous_m IS NULL OR route_distance_from_previous_m >= 0", name="stop_route_distance_nonnegative"),
        CheckConstraint("route_duration_from_previous_min IS NULL OR route_duration_from_previous_min >= 0", name="stop_route_duration_nonnegative"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    itinerary_version_id: Mapped[str] = mapped_column(String(36), ForeignKey("itinerary_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    place_id: Mapped[str] = mapped_column(String(36), ForeignKey("places.id", ondelete="RESTRICT"), nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="planned")
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    original_user_selection: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    selection_source: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    arrival_time_estimate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    visit_duration_estimate_min: Mapped[float | None] = mapped_column(Float)
    route_distance_from_previous_m: Mapped[float | None] = mapped_column(Float)
    route_duration_from_previous_min: Mapped[float | None] = mapped_column(Float)
    added_by: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


Index(
    "uq_itinerary_one_in_progress_stop",
    ItineraryStop.itinerary_version_id,
    unique=True,
    sqlite_where=ItineraryStop.status == "in_progress",
)


class RouteSegment(Base):
    """Provider-measured segment between two stops in one immutable version."""

    __tablename__ = "route_segments"
    __table_args__ = (
        UniqueConstraint("itinerary_version_id", "sequence_number", name="uq_route_segment_sequence"),
        CheckConstraint("sequence_number >= 1", name="route_segment_sequence_positive"),
        CheckConstraint("distance_m IS NULL OR distance_m >= 0", name="route_distance_nonnegative"),
        CheckConstraint("duration_s IS NULL OR duration_s >= 0", name="route_duration_nonnegative"),
        CheckConstraint("coordinate_system IS NULL OR coordinate_system IN ('WGS84', 'GCJ02', 'BD09')", name="route_coordinate_system"),
        CheckConstraint("(geometry IS NULL) = (coordinate_system IS NULL)", name="route_geometry_has_coordinate_system"),
        ForeignKeyConstraint(
            ["itinerary_version_id", "from_stop_id"],
            ["itinerary_stops.itinerary_version_id", "itinerary_stops.id"],
            name="fk_route_segment_from_stop_same_version",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["itinerary_version_id", "to_stop_id"],
            ["itinerary_stops.itinerary_version_id", "itinerary_stops.id"],
            name="fk_route_segment_to_stop_same_version",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    itinerary_version_id: Mapped[str] = mapped_column(String(36), ForeignKey("itinerary_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    from_stop_id: Mapped[str] = mapped_column(String(36), nullable=False)
    to_stop_id: Mapped[str] = mapped_column(String(36), nullable=False)
    travel_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="walking")
    distance_m: Mapped[float | None] = mapped_column(Float)
    duration_s: Mapped[float | None] = mapped_column(Float)
    geometry: Mapped[list[dict] | None] = mapped_column(JSON)
    coordinate_system: Mapped[str | None] = mapped_column(String(10))
    provider_name: Mapped[str | None] = mapped_column(String(100))
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UserConfirmation(Base):
    """Audit record for accepting, rejecting, or undoing a proposal."""

    __tablename__ = "itinerary_user_confirmations"
    __table_args__ = (
        CheckConstraint("action IN ('accepted', 'rejected', 'undone')", name="confirmation_action"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    itinerary_id: Mapped[str] = mapped_column(String(36), ForeignKey("itineraries.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[str] = mapped_column(String(36), ForeignKey("itinerary_versions.id", ondelete="RESTRICT"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    expected_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    resulting_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(String(1_000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UserPlaceSelection(Base):
    """Auditable user action authorizing a Place for one itinerary."""

    __tablename__ = "itinerary_user_place_selections"
    __table_args__ = (
        UniqueConstraint("itinerary_id", "place_id", name="uq_itinerary_user_place_selection"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    itinerary_id: Mapped[str] = mapped_column(String(36), ForeignKey("itineraries.id", ondelete="CASCADE"), nullable=False, index=True)
    place_id: Mapped[str] = mapped_column(String(36), ForeignKey("places.id", ondelete="RESTRICT"), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    exploration_id: Mapped[str | None] = mapped_column(String(36))
    selected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
