"""Idempotent arrival records linking a location event to an itinerary version."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from city_quest.db.models.base import Base


class ArrivalEvent(Base):
    __tablename__ = "arrival_events"
    __table_args__ = (
        UniqueConstraint("exploration_session_id", "place_id", name="uq_arrival_session_place"),
        CheckConstraint("source IN ('device_gps', 'demo_manual')", name="arrival_source"),
        CheckConstraint("status IN ('processed')", name="arrival_status"),
        CheckConstraint("distance_m IS NULL OR distance_m >= 0", name="arrival_distance_nonnegative"),
        Index("ix_arrival_events_itinerary_created", "itinerary_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    exploration_session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exploration_sessions.id", ondelete="CASCADE"), nullable=False,
    )
    itinerary_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("itineraries.id", ondelete="CASCADE"), nullable=False,
    )
    itinerary_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("itinerary_versions.id", ondelete="RESTRICT"), nullable=False,
    )
    place_id: Mapped[str] = mapped_column(String(36), ForeignKey("places.id", ondelete="RESTRICT"), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="processed")
    distance_m: Mapped[float | None] = mapped_column(Float)
    geofence_radius_m: Mapped[int] = mapped_column(nullable=False)
    position_captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
