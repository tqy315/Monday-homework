"""Geofence decision and idempotent arrival workflow response contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from city_quest.domain.itinerary import ItinerarySnapshot, ItineraryWorkflowResult


class ArrivalSource(StrEnum):
    DEVICE_GPS = "device_gps"
    DEMO_MANUAL = "demo_manual"


class ArrivalEventSnapshot(BaseModel):
    event_id: str
    exploration_session_id: str
    itinerary_id: str
    itinerary_version_id: str
    place_id: str
    source: ArrivalSource
    status: str
    distance_m: float | None = None
    geofence_radius_m: int
    position_captured_at: datetime | None = None
    occurred_at: datetime
    duplicate: bool = False


class ArrivalWorkflowResult(BaseModel):
    """Arrival decision, progress update and optional user-confirmed route proposal."""

    model_config = ConfigDict(extra="forbid")

    detected: bool
    reason: str
    event: ArrivalEventSnapshot | None = None
    current_itinerary: ItinerarySnapshot | None = None
    route_update: ItineraryWorkflowResult | None = None
    route_update_error_code: str | None = None
