"""Validated requests for AI and deterministic itinerary revisions."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from city_quest.domain.trip_planning import PlannedDayInput


class AIItineraryRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1)
    base_version_number: int = Field(ge=1)
    instruction: str = Field(min_length=3, max_length=2_000)
    exploration_id: str | None = Field(default=None, max_length=36)


class ManualItineraryRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1)
    base_version_number: int = Field(ge=1)
    exploration_id: str | None = Field(default=None, max_length=36)
    days: list[PlannedDayInput] = Field(min_length=1, max_length=14)
    visited_place_ids: list[str] = Field(default_factory=list, max_length=100)
