"""Routing provider protocol and explicit no-credential implementation."""

from __future__ import annotations

from typing import Protocol

from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import RouteRequest, RouteResponse


class RoutingProvider(Protocol):
    """Calculate a real route with provider-sourced distance and duration."""

    async def calculate_route(
        self,
        request: RouteRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> RouteResponse: ...


class UnconfiguredRoutingProvider:
    """Raise a typed configuration error instead of inventing route metrics."""

    name = "none"

    async def calculate_route(
        self,
        request: RouteRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> RouteResponse:
        raise ProviderError(
            self.name,
            ErrorCode.PROVIDER_NOT_CONFIGURED,
            "No routing provider is configured.",
            attempt_count=1,
        )


def build_routing_provider(settings):
    """Create the selected Routing Adapter without making a startup request."""
    if settings.routing_provider == "amap":
        from city_quest.providers.routing.amap import AmapWalkingRoutingProvider

        return AmapWalkingRoutingProvider(settings)
    return UnconfiguredRoutingProvider()
