"""Persistent exploration session state and its latest position snapshot."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from city_quest.db.models.base import Base


class ExplorationSession(Base):
    """One normal or teacher-demo session with optimistic state revision."""

    __tablename__ = "exploration_sessions"
    __table_args__ = (
        CheckConstraint("mode IN ('normal', 'teacher_demo')", name="exploration_mode"),
        CheckConstraint(
            "status IN ('awaiting_location', 'active', 'paused', 'ended')",
            name="exploration_status",
        ),
        CheckConstraint("state_revision >= 1", name="exploration_revision_positive"),
        CheckConstraint("demo_move_step_m > 0", name="demo_step_positive"),
        Index("ix_exploration_sessions_owner_city", "owner_id", "city_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    itinerary_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("itineraries.id", ondelete="SET NULL"), index=True,
    )
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False)
    city_id: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    current_position: Mapped[dict | None] = mapped_column(JSON)
    demo_start_location: Mapped[dict | None] = mapped_column(JSON)
    demo_move_step_m: Mapped[float] = mapped_column(Float, nullable=False)
    state_revision: Mapped[int] = mapped_column(nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class TrailPoint(Base):
    """One persisted position fix; discontinuities split displayed trail lines."""

    __tablename__ = "trail_points"
    __table_args__ = (
        UniqueConstraint("exploration_session_id", "sequence_number", name="uq_trail_session_sequence"),
        CheckConstraint("sequence_number >= 1", name="trail_sequence_positive"),
        CheckConstraint("coordinate_system IN ('WGS84', 'GCJ02', 'BD09')", name="trail_coordinate_system"),
        CheckConstraint(
            "position_source IN ('device_gps', 'demo_start', 'demo_keyboard', 'demo_reset', 'demo_teleport')",
            name="trail_position_source",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    exploration_session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exploration_sessions.id", ondelete="CASCADE"), nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    coordinate_system: Mapped[str] = mapped_column(String(10), nullable=False)
    position_source: Mapped[str] = mapped_column(String(30), nullable=False)
    is_mock: Mapped[bool] = mapped_column(nullable=False)
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_discontinuity: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
