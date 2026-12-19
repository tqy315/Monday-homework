"""Persisted canonical place data and provider-to-internal identity mapping."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from city_quest.db.models.base import Base


class Place(Base):
    """A normalized place with nullable facts and explicit coordinate provenance."""

    __tablename__ = "places"
    __table_args__ = (
        Index("ix_places_city_normalized_name", "city_id", "normalized_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(600), nullable=False)
    city_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    address: Mapped[str | None] = mapped_column(String(1_000))
    normalized_address: Mapped[str | None] = mapped_column(String(1_200))
    subcategory: Mapped[str | None] = mapped_column(String(300))
    longitude: Mapped[float | None] = mapped_column(Float)
    latitude: Mapped[float | None] = mapped_column(Float)
    coordinate_system: Mapped[str | None] = mapped_column(String(10))
    source_coordinate_system: Mapped[str | None] = mapped_column(String(10))
    coordinate_transform_library: Mapped[str | None] = mapped_column(String(100))
    coordinate_transform_version: Mapped[str | None] = mapped_column(String(30))
    provider_name: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_place_id: Mapped[str | None] = mapped_column(String(200))
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(2_000))
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    geofence_radius_m: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


Index(
    "uq_places_provider_identity",
    Place.provider_name,
    Place.provider_place_id,
    unique=True,
    sqlite_where=Place.provider_place_id.is_not(None),
)


class PlaceProviderIdentity(Base):
    """Provider-specific external identity mapped to one canonical Place row."""

    __tablename__ = "place_provider_identities"

    provider_name: Mapped[str] = mapped_column(String(100), primary_key=True)
    provider_place_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    place_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("places.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PlaceDiscoveryBatch(Base):
    """Persisted result envelope for one threshold-approved POI provider search."""

    __tablename__ = "place_discovery_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    exploration_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    center_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    center_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    coordinate_system: Mapped[str] = mapped_column(String(10), nullable=False)
    search_radius_m: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_name: Mapped[str] = mapped_column(String(100), nullable=False)
    position_source: Mapped[str] = mapped_column(String(30), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    searched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PlaceDiscovery(Base):
    """Session-scoped discovery state, kept independent from itinerary selection."""

    __tablename__ = "place_discoveries"
    __table_args__ = (
        UniqueConstraint("exploration_id", "place_id", name="uq_place_discoveries_exploration_place"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    exploration_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    discovery_batch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("place_discovery_batches.id", ondelete="CASCADE"), nullable=False,
    )
    place_id: Mapped[str] = mapped_column(String(36), ForeignKey("places.id", ondelete="CASCADE"), nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    discovery_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    discovery_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    coordinate_system: Mapped[str] = mapped_column(String(10), nullable=False)
    search_radius_m: Mapped[int] = mapped_column(Integer, nullable=False)
    discovery_source: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="discovered")
    is_saved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    is_new_to_user: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DiscoverySessionState(Base):
    """Last accepted search center/time for threshold and cooldown decisions."""

    __tablename__ = "discovery_session_states"

    exploration_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    last_search_longitude: Mapped[float | None] = mapped_column(Float)
    last_search_latitude: Mapped[float | None] = mapped_column(Float)
    coordinate_system: Mapped[str | None] = mapped_column(String(10))
    last_searched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
