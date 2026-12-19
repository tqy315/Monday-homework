"""Validated user constraints and persisted multi-day plan output."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TripPlanningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: str = Field(min_length=1, max_length=128)
    destination: str = Field(min_length=1, max_length=100)
    destination_city_id: str = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date
    travelers: int = Field(default=1, ge=1, le=20)
    interests: list[str] = Field(min_length=1, max_length=8)
    pace: Literal["relaxed", "moderate", "packed"] = "moderate"
    travel_preference: Literal["walking", "public_transport", "driving", "mixed"] = "walking"
    must_visit: list[str] = Field(default_factory=list, max_length=8)
    excluded_types: list[str] = Field(default_factory=list, max_length=10)
    special_requirements: str = Field(default="", max_length=1_000)
    title: str | None = Field(default=None, max_length=300)

    @field_validator("destination", "destination_city_id")
    @classmethod
    def trim_destination(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("destination cannot be blank")
        return value

    @field_validator("interests", "must_visit", "excluded_types")
    @classmethod
    def trim_values(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if len(cleaned) != len(set(item.casefold() for item in cleaned)):
            raise ValueError("values must be unique")
        return cleaned

    @model_validator(mode="after")
    def validate_trip_dates(self) -> "TripPlanningRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date cannot be before start_date")
        if (self.end_date - self.start_date).days > 13:
            raise ValueError("Trip duration cannot exceed 14 calendar days")
        return self

    @property
    def day_count(self) -> int:
        return (self.end_date - self.start_date).days + 1

    @property
    def trip_title(self) -> str:
        return self.title or f"{self.destination} {self.start_date.isoformat()} 行程"


class PlannedStopInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    place_id: str = Field(min_length=1, max_length=36)
    arrival_time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    visit_duration_min: int = Field(ge=15, le=480)
    notes: str = Field(default="建议安排", max_length=300)


class PlannedDayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    theme: str = Field(min_length=1, max_length=120)
    overview: str = Field(min_length=1, max_length=500)
    stops: list[PlannedStopInput] = Field(default_factory=list, max_length=6)
    notes: str = Field(default="", max_length=500)


class DailyPlan(BaseModel):
    """One calendar day in a candidate plan with transparent route support."""

    date: date
    theme: str
    overview: str
    stops: list[dict]
    notes: str = ""
    route_support: Literal["provider_walking", "unsupported_transport", "no_interplace_route"]
    is_mock: bool = False
