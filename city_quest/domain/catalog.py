"""REST contracts for searched Places and session discoveries."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from city_quest.domain.discovery import DiscoveryStatus
from city_quest.domain.places import PlaceRecord


class PlaceSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keywords: str = Field(min_length=1, max_length=120)
    city_id: str = Field(min_length=1, max_length=100)
    city_name: str = Field(min_length=1, max_length=100)
    limit: int = Field(default=20, ge=1, le=25)


class PlaceSearchItem(BaseModel):
    place: PlaceRecord
    distance_m: float | None = None
    is_mock: bool


class PlaceSearchResponse(BaseModel):
    provider_name: str
    is_mock: bool
    places: list[PlaceSearchItem]


class ExplorationDiscoveryItem(BaseModel):
    exploration_id: str
    place: PlaceRecord
    status: DiscoveryStatus
    discovered_at: datetime
    discovery_source: str
    is_mock: bool
    is_saved: bool = False


class SaveDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    saved: bool


class SelectDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    itinerary_id: str = Field(min_length=1, max_length=36)
    actor_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1)
