"""Validated request and response data shared by provider adapters."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


CoordinateSystem = Literal["WGS84", "GCJ02", "BD09"]
TravelMode = Literal["walking", "cycling", "driving", "transit"]


class Coordinates(BaseModel):
    """A geographic point whose coordinate reference system is explicit."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    coordinate_system: CoordinateSystem


class NearbyPlacesRequest(BaseModel):
    """Validated input for a nearby-place provider query."""

    model_config = ConfigDict(extra="forbid")

    center: Coordinates
    radius_m: int = Field(ge=50, le=50_000)
    categories: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=20, ge=1, le=100)


class PlaceSearchRequest(BaseModel):
    """Keyword/category POI search with explicit city and bounded pagination."""

    model_config = ConfigDict(extra="forbid")

    keywords: str = Field(min_length=1, max_length=120)
    city: str = Field(min_length=1, max_length=100)
    city_limit: bool = True
    categories: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=20, ge=1, le=25)
    page: int = Field(default=1, ge=1, le=100)

    @field_validator("keywords", "city")
    @classmethod
    def normalize_search_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("search text cannot be blank")
        return normalized


class PlaceDetailsRequest(BaseModel):
    """Provider place identity for detail lookup."""

    model_config = ConfigDict(extra="forbid")

    provider_place_id: str = Field(min_length=1, max_length=200)


class PlaceResult(BaseModel):
    """Provider-sourced place candidate; unknown provider fields remain optional."""

    model_config = ConfigDict(extra="forbid")

    provider_place_id: str | None = None
    name: str = Field(min_length=1, max_length=300)
    address: str | None = None
    category: str | None = None
    typecode: str | None = None
    city_name: str | None = None
    district_name: str | None = None
    phone: str | None = None
    coordinates: Coordinates | None = None
    source_name: str
    source_url: str | None = None
    verification_status: Literal["unverified", "partially_verified", "verified"] = "unverified"
    source_type: Literal["provider", "web_research", "curated", "demo"] = "provider"
    is_mock: bool = False

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("place name cannot be blank")
        return normalized


class PlaceDetailsResponse(BaseModel):
    """Normalized detail response with provider identity and source metadata."""

    place: PlaceResult
    provider_name: str
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    warnings: list[str] = Field(default_factory=list)
    is_mock: bool = False


class ProviderCallRecord(BaseModel):
    """Per-HTTP-attempt quota/latency record without keys or search payloads."""

    provider_name: str
    operation: Literal["keyword_search", "nearby_search", "place_details", "walking_route"]
    status: Literal["succeeded", "failed"]
    duration_ms: float = Field(ge=0)
    attempt: int = Field(ge=1)
    http_status: int | None = None
    provider_error_code: str | None = None
    provider_request_id: str | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    is_mock: bool = False


class NearbyPlacesResponse(BaseModel):
    """Validated place results and provider provenance for one search batch."""

    places: list[PlaceResult]
    provider_name: str
    searched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    warnings: list[str] = Field(default_factory=list)
    source_type: Literal["provider", "demo"] = "provider"
    is_mock: bool = False


class RouteRequest(BaseModel):
    """Origin, destination, and explicitly tagged coordinate systems for a route."""

    model_config = ConfigDict(extra="forbid")

    origin: Coordinates
    destination: Coordinates
    travel_mode: TravelMode


class RouteStep(BaseModel):
    """One ordered walking step with provider distances and optional polyline."""

    sequence_number: int = Field(ge=1)
    instruction: str = Field(min_length=1, max_length=1_000)
    road: str | None = None
    orientation: str | None = None
    distance_m: float = Field(ge=0)
    duration_s: float = Field(ge=0)
    geometry: list[Coordinates] | None = None


class RouteResponse(BaseModel):
    """Provider-measured route with nullable geometry and ordered step details."""

    origin: Coordinates
    destination: Coordinates
    travel_mode: TravelMode
    distance_m: float | None = Field(default=None, ge=0)
    duration_s: float | None = Field(default=None, ge=0)
    geometry: list[Coordinates] | None = None
    geometry_status: Literal["available", "unavailable"] = "unavailable"
    segments: list[RouteStep] = Field(default_factory=list)
    provider_name: str
    measured_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    route_status: Literal["available", "unavailable"]
    warnings: list[str] = Field(default_factory=list)
    is_mock: bool = False
    provider_request_id: str | None = None

    @model_validator(mode="after")
    def validate_geometry_contract(self) -> "RouteResponse":
        if self.geometry_status == "available":
            if self.route_status != "available" or self.geometry is None or len(self.geometry) < 2:
                raise ValueError("available route geometry requires a complete route with at least two points")
            systems = {point.coordinate_system for point in self.geometry}
            if len(systems) != 1:
                raise ValueError("route geometry must use one explicit coordinate system")
        elif self.geometry is not None:
            raise ValueError("unavailable route geometry must be null")
        return self

    def to_route_segment_values(
        self,
        *,
        itinerary_version_id: str,
        sequence_number: int,
        from_stop_id: str,
        to_stop_id: str,
    ) -> dict:
        """Map this leg to E1 RouteSegment fields without writing to the database."""
        if self.route_status != "available":
            raise ValueError("An unavailable route cannot be stored as a measured RouteSegment")
        coordinate_system = self.geometry[0].coordinate_system if self.geometry else None
        return {
            "itinerary_version_id": itinerary_version_id,
            "sequence_number": sequence_number,
            "from_stop_id": from_stop_id,
            "to_stop_id": to_stop_id,
            "travel_mode": self.travel_mode,
            "distance_m": self.distance_m,
            "duration_s": self.duration_s,
            "geometry": [point.model_dump(mode="json") for point in self.geometry] if self.geometry else None,
            "coordinate_system": coordinate_system,
            "provider_name": self.provider_name,
            "is_mock": self.is_mock,
        }


class KnowledgeSearchRequest(BaseModel):
    """A source search scoped to one place and a user query."""

    model_config = ConfigDict(extra="forbid")

    place_id: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=2_000)
    language: str = Field(default="zh-CN", min_length=2, max_length=16)
    max_sources: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def strip_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query cannot be blank")
        return normalized


class KnowledgeSourceResult(BaseModel):
    """Citation metadata and a short permitted excerpt for one source."""

    title: str = Field(min_length=1, max_length=500)
    source_url: str
    publisher: str | None = None
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    excerpt: str = Field(max_length=2_000)
    reliability_level: Literal["official", "reliable_secondary", "unverified"]
    verification_status: Literal["unverified", "partially_verified", "verified"]


class KnowledgeSearchResponse(BaseModel):
    """Source results scoped to the requested place and query."""

    place_id: str
    sources: list[KnowledgeSourceResult]
    provider_name: str
    warnings: list[str] = Field(default_factory=list)
    is_mock: bool = False


class StructuredGenerationRequest(BaseModel):
    """Role instructions and validated context passed to an LLM adapter."""

    agent_name: str = Field(min_length=1, max_length=128)
    role: str = Field(min_length=1, max_length=2_000)
    task: str = Field(min_length=1, max_length=4_000)
    context: dict
    system_instructions: str = Field(default="", max_length=8_000)
    loop_remaining_seconds: float | None = Field(default=None, gt=0)


class LLMCallRecord(BaseModel):
    """Safe provider metadata without prompts, credentials, or user payloads."""

    provider_name: str
    model_name: str
    provider_request_id: str | None = None
    duration_ms: float = Field(ge=0)
    attempts: int = Field(ge=1)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    status: Literal["succeeded", "mock"]
    is_mock: bool = False


OutputT = TypeVar("OutputT", bound=BaseModel)


class LLMGenerationResult(BaseModel, Generic[OutputT]):
    """Validated model output and the record for the call that produced it."""

    output: OutputT
    call: LLMCallRecord
