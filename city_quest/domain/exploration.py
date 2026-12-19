"""Exploration session and explicit position-source contracts for Phase F1."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.discovery import DiscoveryCandidate, DiscoveryDecision


class ExplorationMode(StrEnum):
    NORMAL = "normal"
    TEACHER_DEMO = "teacher_demo"


class ExplorationStatus(StrEnum):
    AWAITING_LOCATION = "awaiting_location"
    ACTIVE = "active"
    PAUSED = "paused"
    ENDED = "ended"


class PositionSource(StrEnum):
    DEVICE_GPS = "device_gps"
    DEMO_START = "demo_start"
    DEMO_KEYBOARD = "demo_keyboard"
    DEMO_RESET = "demo_reset"
    DEMO_TELEPORT = "demo_teleport"


class MoveDirection(StrEnum):
    NORTH = "up"
    SOUTH = "down"
    WEST = "left"
    EAST = "right"


class PositionFix(BaseModel):
    """Latest accepted coordinates, kept in their original coordinate system."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    point: GeoPoint
    source: PositionSource
    accuracy_m: float | None = Field(default=None, gt=0, le=500)
    captured_at: datetime
    received_at: datetime
    is_mock: bool

    @model_validator(mode="after")
    def source_provenance_is_consistent(self) -> "PositionFix":
        if self.source == PositionSource.DEVICE_GPS:
            if self.is_mock or self.accuracy_m is None:
                raise ValueError("device GPS fixes require accuracy and cannot be marked as Mock")
        elif not self.is_mock or self.accuracy_m is not None:
            raise ValueError("demo positions must be marked Mock and cannot claim GPS accuracy")
        if self.captured_at.tzinfo is None or self.received_at.tzinfo is None:
            raise ValueError("position timestamps must include a timezone")
        return self


class CreateExplorationRequest(BaseModel):
    """Create a normal session awaiting GPS or a demo at an explicit start point."""

    model_config = ConfigDict(extra="forbid")

    owner_id: str = Field(min_length=1, max_length=128)
    city_id: str = Field(min_length=1, max_length=100)
    mode: ExplorationMode
    itinerary_id: str | None = Field(default=None, min_length=1, max_length=36)
    demo_start_location: GeoPoint | None = None

    @model_validator(mode="after")
    def validate_start_location(self) -> "CreateExplorationRequest":
        if self.mode == ExplorationMode.TEACHER_DEMO and self.demo_start_location is None:
            raise ValueError("teacher_demo sessions require an explicit demo start location")
        if self.mode == ExplorationMode.NORMAL and self.demo_start_location is not None:
            raise ValueError("normal sessions cannot accept a demo start location")
        return self


class DevicePositionUpdate(BaseModel):
    """Client GPS sample. The server assigns the trusted source label."""

    model_config = ConfigDict(extra="forbid")

    point: GeoPoint
    accuracy_m: float = Field(gt=0, le=500)
    captured_at: datetime
    expected_revision: int = Field(ge=1)

    @model_validator(mode="after")
    def require_timezone(self) -> "DevicePositionUpdate":
        if self.captured_at.tzinfo is None:
            raise ValueError("captured_at must include a timezone")
        return self


class DemoMoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: MoveDirection
    expected_revision: int = Field(ge=1)


class SessionRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class DemoTeleportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: GeoPoint
    expected_revision: int = Field(ge=1)


class SwitchExplorationModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ExplorationMode
    expected_revision: int = Field(ge=1)
    demo_start_location: GeoPoint | None = None

    @model_validator(mode="after")
    def require_demo_start(self) -> "SwitchExplorationModeRequest":
        if self.mode == ExplorationMode.TEACHER_DEMO and self.demo_start_location is None:
            raise ValueError("Switching to teacher_demo requires an explicit demo start location")
        if self.mode == ExplorationMode.NORMAL and self.demo_start_location is not None:
            raise ValueError("Switching to normal mode cannot include a demo start location")
        return self


class DemoArrivalTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    place_id: str = Field(min_length=1, max_length=36)
    expected_revision: int = Field(ge=1)


class ExplorationSessionSnapshot(BaseModel):
    """Current session state suitable for API clients and future frontends."""

    session_id: str
    owner_id: str
    city_id: str
    itinerary_id: str | None = None
    mode: ExplorationMode
    status: ExplorationStatus
    current_position: PositionFix | None
    demo_start_location: GeoPoint | None
    demo_move_step_m: float
    state_revision: int
    created_at: datetime
    updated_at: datetime
    latest_trail_point: "TrailPointSnapshot | None" = None
    trail_point_created: bool = False
    discovery_summary: "DiscoveryUpdateSummary | None" = None
    arrival_summary: dict | None = None


class TrailPointSnapshot(BaseModel):
    trail_point_id: str
    exploration_session_id: str
    sequence_number: int = Field(ge=1)
    point: GeoPoint
    source: PositionSource
    is_mock: bool
    accuracy_m: float | None = None
    captured_at: datetime
    received_at: datetime
    is_discontinuity: bool


class DiscoveryUpdateSummary(BaseModel):
    attempted: bool
    triggered: bool
    reason: str
    distance_since_last_search_m: float | None = None
    cooldown_remaining_seconds: float = 0
    candidates: list[DiscoveryCandidate] = Field(default_factory=list)
    error_code: str | None = None
    is_mock: bool = False
