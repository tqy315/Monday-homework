"""Typed itinerary state, proposal inputs, and immutable snapshot outputs."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from city_quest.domain.coordinates import GeoPoint
from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.providers.contracts import Coordinates


class TripStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ItineraryStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"


class VersionStatus(StrEnum):
    ACTIVE = "active"
    CANDIDATE = "candidate"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class StopStatus(StrEnum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    REMOVED = "removed"


class SelectionSource(StrEnum):
    USER = "user"
    DISCOVERY = "discovery"
    AGENT = "agent"


class ConfirmationAction(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNDONE = "undone"


class ItineraryChangeReason(StrEnum):
    INITIAL_PLAN = "initial_plan"
    PLACE_ADDED = "place_added"
    PLACE_REMOVED = "place_removed"
    PREFERENCE_CHANGED = "preference_changed"
    MANUAL_REORDER = "manual_reorder"
    ROUTE_UPDATED = "route_updated"


class ItineraryConflict(ApplicationError):
    """Expected state/version conflict requiring the client to refresh."""

    def __init__(self, message: str = "The itinerary changed. Reload and retry.") -> None:
        super().__init__(ErrorCode.ITINERARY_CONFLICT, message, status_code=409)


class ItineraryInvariantError(ApplicationError):
    """A requested snapshot violates user or progress protection rules."""

    def __init__(self, message: str) -> None:
        super().__init__(ErrorCode.ITINERARY_INVARIANT, message, status_code=422)


class StopSpec(BaseModel):
    """One proposed stop. User choices are recorded explicitly in each snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    place_id: str = Field(min_length=1, max_length=36)
    status: StopStatus = StopStatus.PLANNED
    is_locked: bool = False
    original_user_selection: bool = False
    selection_source: SelectionSource = SelectionSource.USER
    arrival_time_estimate: datetime | None = None
    visit_duration_estimate_min: float | None = Field(default=None, ge=0)
    route_distance_from_previous_m: float | None = Field(default=None, ge=0)
    route_duration_from_previous_min: float | None = Field(default=None, ge=0)
    added_by: str = Field(default="user", pattern="^(user|agent)$")
    completed_at: datetime | None = None

    @model_validator(mode="after")
    def original_selection_requires_user(self) -> "StopSpec":
        if self.original_user_selection and self.selection_source != SelectionSource.USER:
            raise ValueError("original user selection requires user selection source")
        return self


class ItineraryStopSnapshot(StopSpec):
    """Read-only itinerary stop with its canonical Place display name."""

    place_name: str = Field(min_length=1, max_length=300)


class ItinerarySnapshot(BaseModel):
    """Read contract containing one immutable version and its current marker."""

    model_config = ConfigDict(frozen=True)

    itinerary_id: str
    trip_id: str
    title: str = ""
    version_id: str
    version_number: int
    based_on_version_number: int | None
    status: VersionStatus
    itinerary_status: ItineraryStatus
    state_revision: int
    travel_mode: str
    time_budget_min: int | None
    start_location: dict | None
    created_reason: ItineraryChangeReason
    stops: list[ItineraryStopSnapshot]
    route_segments: list["RouteSegmentSnapshot"] = Field(default_factory=list)
    planning_request: dict | None = None
    daily_plan: list[dict] = Field(default_factory=list)
    created_at: datetime
class RouteSegmentSnapshot(BaseModel):
    """Provider-measured route leg exposed with an itinerary version."""

    sequence_number: int = Field(ge=1)
    from_place_id: str
    to_place_id: str
    travel_mode: str
    distance_m: float | None = Field(default=None, ge=0)
    duration_s: float | None = Field(default=None, ge=0)
    geometry: list[Coordinates] | None = None
    coordinate_system: str | None = None
    provider_name: str | None = None
    is_mock: bool


class RouteSegmentSpec(BaseModel):
    """A route leg prepared by the deterministic Routing Provider service."""

    from_place_id: str = Field(min_length=1)
    to_place_id: str = Field(min_length=1)
    travel_mode: str = Field(default="walking", pattern="^walking$")
    distance_m: float = Field(ge=0)
    duration_s: float = Field(ge=0)
    geometry: list[Coordinates] = Field(min_length=2)
    coordinate_system: str = Field(pattern="^(WGS84|GCJ02|BD09)$")
    provider_name: str = Field(min_length=1)
    is_mock: bool = False

    @model_validator(mode="after")
    def geometry_matches_coordinate_system(self) -> "RouteSegmentSpec":
        if any(point.coordinate_system != self.coordinate_system for point in self.geometry):
            raise ValueError("All route geometry points must match the declared coordinate system")
        return self


class ItineraryChangeSummary(BaseModel):
    """Machine-readable comparison suitable for an API or future map UI."""

    added_place_ids: list[str] = Field(default_factory=list)
    removed_place_ids: list[str] = Field(default_factory=list)
    moved_place_ids: list[str] = Field(default_factory=list)
    old_distance_m: float | None = None
    new_distance_m: float | None = None
    distance_delta_m: float | None = None
    old_duration_s: float | None = None
    new_duration_s: float | None = None
    duration_delta_s: float | None = None
    changed_day_dates: list[str] = Field(default_factory=list)


class ItineraryWorkflowResult(BaseModel):
    """Super Agent trace plus current/candidate snapshots and their comparison."""

    workflow: dict
    current: ItinerarySnapshot | None = None
    candidate: ItinerarySnapshot | None = None
    change: ItineraryChangeSummary


class VersionProposal(BaseModel):
    """Service input for producing a candidate without replacing the active plan."""

    model_config = ConfigDict(extra="forbid")

    itinerary_id: str
    expected_revision: int = Field(ge=1)
    stops: list[StopSpec] = Field(min_length=1, max_length=100)
    created_by: str = Field(min_length=1, max_length=30)
    change_reason: str = Field(default="", max_length=1_000)
    travel_mode: str = Field(default="walking", pattern="^(walking|cycling|driving|transit|mixed)$")
    time_budget_min: int | None = Field(default=None, ge=1, le=10_080)
    start_location: GeoPoint | None = None
    created_reason: ItineraryChangeReason = ItineraryChangeReason.PLACE_ADDED
    route_segments: list[RouteSegmentSpec] = Field(default_factory=list)
    planning_request: dict | None = None
    daily_plan: list[dict] = Field(default_factory=list)
    source_version_number: int | None = Field(default=None, ge=1)
    user_removed_place_ids: list[str] = Field(default_factory=list, max_length=100)
    actor_id: str | None = Field(default=None, min_length=1, max_length=128)


class InitialItineraryInput(BaseModel):
    """Explicit user intent and trip settings for deterministic initial planning."""

    owner_id: str = Field(min_length=1, max_length=128)
    city_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    selected_place_ids: list[str] = Field(min_length=1, max_length=100)
    travel_mode: str = Field(default="walking", pattern="^walking$")
    time_budget_min: int | None = Field(default=None, ge=1, le=10_080)
    start_location: GeoPoint | None = None
