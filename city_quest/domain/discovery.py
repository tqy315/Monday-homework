"""Deterministic threshold, cooldown, cache, and discovery-state contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import StrEnum

from geographiclib.geodesic import Geodesic
from pydantic import BaseModel, ConfigDict, Field, field_validator

from city_quest.domain.coordinates import CoordinateSystem, GeoPoint


class DiscoveryStatus(StrEnum):
    """User-visible lifecycle independent from itinerary membership."""

    DISCOVERED = "discovered"
    VIEWED = "viewed"
    SELECTED = "selected"
    DISMISSED = "dismissed"


class DiscoverySettings(BaseModel):
    """Configurable D3 trigger and provider limits."""

    search_radius_m: int = Field(default=800, ge=50, le=50_000)
    movement_trigger_m: float = Field(default=150, gt=0, le=10_000)
    cooldown_seconds: float = Field(default=30, ge=0, le=86_400)
    max_results: int = Field(default=20, ge=1, le=100)
    duplicate_distance_m: float = Field(default=30, gt=0, le=1_000)
    default_categories: list[str] = Field(
        default_factory=lambda: ["风景名胜", "博物馆", "公园"],
        min_length=1,
        max_length=20,
    )

    @field_validator("default_categories")
    @classmethod
    def normalize_categories(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values if value.strip()]
        if not normalized:
            raise ValueError("at least one default discovery category is required")
        return normalized


class DiscoveryDecision(BaseModel):
    """Result of a deterministic should-search decision."""

    should_search: bool
    reason: str
    distance_since_last_search_m: float | None = None
    cooldown_remaining_seconds: float = 0


class DiscoveryCandidate(BaseModel):
    """Validated candidate before persistence and user status handling."""

    place_id: str
    provider_place_id: str | None
    name: str
    coordinates: GeoPoint | None
    status: DiscoveryStatus = DiscoveryStatus.DISCOVERED
    is_new_to_user: bool = True
    source_name: str
    is_mock: bool = False


def distance_m(left: GeoPoint, right: GeoPoint) -> float:
    """Measure WGS84 geodesic distance after callers ensure a shared CRS."""
    if left.coordinate_system != right.coordinate_system:
        raise ValueError("distance requires matching coordinate systems")
    return Geodesic.WGS84.Inverse(left.latitude, left.longitude, right.latitude, right.longitude)["s12"]


def decide_discovery(
    current: GeoPoint,
    *,
    last_center: GeoPoint | None,
    last_searched_at: datetime | None,
    now: datetime | None,
    settings: DiscoverySettings,
) -> DiscoveryDecision:
    """Apply movement threshold first and then the configured cooldown."""
    current_wgs84 = current
    moved = distance_m(current_wgs84, last_center) if last_center else None
    if last_center is None:
        return DiscoveryDecision(should_search=True, reason="no_previous_search", distance_since_last_search_m=moved)
    if moved is None or moved < settings.movement_trigger_m:
        return DiscoveryDecision(should_search=False, reason="movement_threshold_not_reached", distance_since_last_search_m=moved)
    current_time = _as_utc(now or datetime.now(timezone.utc))
    if last_searched_at is not None:
        elapsed = max(0.0, (current_time - _as_utc(last_searched_at)).total_seconds())
        remaining = max(0.0, settings.cooldown_seconds - elapsed)
        if remaining > 0:
            return DiscoveryDecision(
                should_search=False,
                reason="cooldown_active",
                distance_since_last_search_m=moved,
                cooldown_remaining_seconds=remaining,
            )
    return DiscoveryDecision(should_search=True, reason="movement_threshold_and_cooldown_ready", distance_since_last_search_m=moved)


def _as_utc(value: datetime) -> datetime:
    """Interpret SQLite's naive timestamp as UTC and normalize aware values."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
