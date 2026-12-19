"""Normalize Provider keyword-search results into canonical Place records."""

from __future__ import annotations

from sqlalchemy.orm import Session

from city_quest.domain.catalog import PlaceSearchInput, PlaceSearchItem, PlaceSearchResponse
from city_quest.domain.coordinates import CoordinateSystem, GeoPoint
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType, VerificationStatus
from city_quest.providers.contracts import NearbyPlacesResponse, PlaceSearchRequest
from city_quest.providers.places.base import PlacesProvider
from city_quest.services.places import PlaceService


class PlaceSearchService:
    def __init__(self, session: Session, provider: PlacesProvider) -> None:
        self.provider = provider
        self.places = PlaceService(session)

    async def search(
        self,
        request: PlaceSearchInput,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> PlaceSearchResponse:
        provider_request = PlaceSearchRequest(
            keywords=request.keywords,
            city=request.city_name,
            city_limit=True,
            limit=request.limit,
        )
        result = await self.provider.search_places(
            provider_request,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        return self.persist_results(request, result)

    def persist_results(
        self,
        request: PlaceSearchInput,
        result: NearbyPlacesResponse,
    ) -> PlaceSearchResponse:
        """Normalize and persist an already obtained Provider response once."""
        items = []
        for item in result.places[: request.limit]:
            category = self._category(item.category)
            coordinates = None
            if item.coordinates is not None:
                coordinates = GeoPoint(
                    longitude=item.coordinates.longitude,
                    latitude=item.coordinates.latitude,
                    coordinate_system=CoordinateSystem(item.coordinates.coordinate_system),
                )
            saved = self.places.upsert(PlaceData(
                name=item.name,
                city_id=request.city_id,
                category=category,
                address=item.address,
                subcategory=item.category,
                coordinates=coordinates,
                provider_name=result.provider_name,
                provider_place_id=item.provider_place_id,
                source_name=item.source_name,
                source_url=item.source_url,
                source_type=PlaceSourceType.DEMO if result.is_mock else PlaceSourceType.PROVIDER,
                verification_status=VerificationStatus(item.verification_status),
            ))
            items.append(PlaceSearchItem(
                place=saved.place,
                distance_m=None,
                is_mock=result.is_mock or item.is_mock,
            ))
        return PlaceSearchResponse(
            provider_name=result.provider_name,
            is_mock=result.is_mock,
            places=items,
        )

    @staticmethod
    def _category(raw: str | None) -> PlaceCategory:
        value = (raw or "").casefold()
        if "博物馆" in value or "museum" in value:
            return PlaceCategory.MUSEUM
        if "公园" in value or "park" in value:
            return PlaceCategory.PARK
        if "广场" in value or "square" in value:
            return PlaceCategory.PUBLIC_SPACE
        if "古迹" in value or "历史" in value or "historic" in value:
            return PlaceCategory.HISTORIC_SITE
        if "景点" in value or "风景" in value or "scenic" in value:
            return PlaceCategory.LANDMARK
        if value:
            return PlaceCategory.CULTURAL_SITE
        return PlaceCategory.OTHER
