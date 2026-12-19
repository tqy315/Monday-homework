"""Places provider protocol and explicit no-credential implementation."""

from __future__ import annotations

from typing import Protocol

from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import (
    NearbyPlacesRequest,
    NearbyPlacesResponse,
    PlaceDetailsRequest,
    PlaceDetailsResponse,
    PlaceSearchRequest,
)


class PlacesProvider(Protocol):
    """Search places by keyword or proximity and resolve provider identities."""

    async def search_places(self, request: PlaceSearchRequest, **trace: str) -> NearbyPlacesResponse: ...

    async def search_nearby(self, request: NearbyPlacesRequest, **trace: str) -> NearbyPlacesResponse: ...

    async def get_place_details(self, request: PlaceDetailsRequest, **trace: str) -> PlaceDetailsResponse: ...


class UnconfiguredPlacesProvider:
    """Fail clearly until a real Places Adapter is selected and configured."""

    name = "none"

    async def search_nearby(self, request: NearbyPlacesRequest, **trace: str) -> NearbyPlacesResponse:
        raise ProviderError(
            self.name,
            ErrorCode.PROVIDER_NOT_CONFIGURED,
            "No places provider is configured.",
        )

    async def search_places(self, request: PlaceSearchRequest, **trace: str) -> NearbyPlacesResponse:
        raise ProviderError(self.name, ErrorCode.PROVIDER_NOT_CONFIGURED, "No places provider is configured.")

    async def get_place_details(self, request: PlaceDetailsRequest, **trace: str) -> PlaceDetailsResponse:
        raise ProviderError(self.name, ErrorCode.PROVIDER_NOT_CONFIGURED, "No places provider is configured.")
