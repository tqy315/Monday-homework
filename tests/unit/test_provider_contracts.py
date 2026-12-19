"""Provider request/response schemas and explicit unconfigured behavior."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel, ValidationError

from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import (
    Coordinates,
    KnowledgeSearchRequest,
    NearbyPlacesRequest,
    PlaceResult,
    RouteRequest,
    RouteResponse,
    StructuredGenerationRequest,
)
from city_quest.providers.knowledge.base import UnconfiguredKnowledgeProvider
from city_quest.providers.llm.base import UnconfiguredLLMProvider
from city_quest.providers.places.base import UnconfiguredPlacesProvider
from city_quest.providers.routing.base import UnconfiguredRoutingProvider


def test_coordinates_and_nearby_request_enforce_ranges_and_coordinate_system() -> None:
    point = Coordinates(latitude=28.2, longitude=112.9, coordinate_system="GCJ02")
    request = NearbyPlacesRequest(center=point, radius_m=800, categories=["museum"], limit=5)
    assert request.center.coordinate_system == "GCJ02"
    with pytest.raises(ValidationError):
        Coordinates(latitude=91, longitude=112, coordinate_system="GCJ02")
    with pytest.raises(ValidationError):
        NearbyPlacesRequest(center=point, radius_m=1, limit=5)


def test_place_contract_requires_provenance_and_rejects_blank_name() -> None:
    place = PlaceResult(name="  湖南博物院  ", source_name="user_selected_provider")
    assert place.name == "湖南博物院"
    assert place.source_type == "provider"
    assert place.is_mock is False
    with pytest.raises(ValidationError):
        PlaceResult(name="   ", source_name="provider")


def test_route_contract_can_express_unavailable_without_invented_metrics() -> None:
    origin = Coordinates(latitude=28.2, longitude=112.9, coordinate_system="GCJ02")
    destination = Coordinates(latitude=28.21, longitude=112.91, coordinate_system="GCJ02")
    request = RouteRequest(origin=origin, destination=destination, travel_mode="walking")
    result = RouteResponse(
        origin=request.origin,
        destination=request.destination,
        travel_mode=request.travel_mode,
        provider_name="none",
        route_status="unavailable",
    )
    assert result.distance_m is None
    assert result.duration_s is None


def test_all_unconfigured_providers_return_the_same_typed_error_code() -> None:
    async def check() -> list[ProviderError]:
        places = UnconfiguredPlacesProvider()
        routing = UnconfiguredRoutingProvider()
        knowledge = UnconfiguredKnowledgeProvider()
        llm = UnconfiguredLLMProvider()
        point_a = Coordinates(latitude=28.2, longitude=112.9, coordinate_system="GCJ02")
        point_b = Coordinates(latitude=28.21, longitude=112.91, coordinate_system="GCJ02")
        calls = [
            lambda: places.search_nearby(NearbyPlacesRequest(center=point_a, radius_m=800)),
            lambda: routing.calculate_route(RouteRequest(origin=point_a, destination=point_b, travel_mode="walking")),
            lambda: knowledge.search(KnowledgeSearchRequest(place_id="place-1", query="history")),
            lambda: llm.generate_structured(
                StructuredGenerationRequest(
                    agent_name="test_agent", role="test role", task="summarize", context={},
                ),
                BaseModel,
            ),
        ]
        errors: list[ProviderError] = []
        for call in calls:
            with pytest.raises(ProviderError) as captured:
                await call()
            errors.append(captured.value)
        return errors

    errors = asyncio.run(check())
    assert [error.code for error in errors] == [ErrorCode.PROVIDER_NOT_CONFIGURED] * 4
    assert all(error.status_code == 503 for error in errors)
