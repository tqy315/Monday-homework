"""Dynamic nearby discovery service with deterministic trigger/cache/status behavior."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.db.models.place import DiscoverySessionState, PlaceDiscovery, PlaceDiscoveryBatch
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.domain.discovery import (
    DiscoveryCandidate,
    DiscoveryDecision,
    DiscoverySettings,
    DiscoveryStatus,
    decide_discovery,
    distance_m,
)
from city_quest.domain.places import PlaceCategory, PlaceData, VerificationStatus
from city_quest.providers.contracts import NearbyPlacesRequest
from city_quest.providers.places.base import PlacesProvider
from city_quest.repositories.discovery import DiscoveryRepository
from city_quest.services.places import PlaceService


class DiscoveryService:
    """Decide whether to search, call Provider, persist batch/results, and expose status."""

    def __init__(
        self,
        session: Session,
        places_provider: PlacesProvider,
        *,
        settings: DiscoverySettings | None = None,
        transformer: CoordinateTransformer | None = None,
        now_fn=None,
    ) -> None:
        self.session = session
        self.repository = DiscoveryRepository(session)
        self.place_service = PlaceService(session, transformer=transformer)
        self.places_provider = places_provider
        self.settings = settings or DiscoverySettings()
        self.transformer = transformer or CoordinateTransformer()
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    def should_search(self, exploration_id: str, current: GeoPoint, *, now: datetime | None = None) -> DiscoveryDecision:
        """Evaluate threshold/cooldown without making a Provider call."""
        state = self.repository.get_session_state(exploration_id)
        last_center = None
        if state and state.last_search_longitude is not None and state.last_search_latitude is not None and state.coordinate_system:
            last_center = GeoPoint(
                longitude=state.last_search_longitude,
                latitude=state.last_search_latitude,
                coordinate_system=CoordinateSystem(state.coordinate_system),
            )
        return decide_discovery(
            current,
            last_center=last_center,
            last_searched_at=state.last_searched_at if state else None,
            now=now or self.now_fn(),
            settings=self.settings,
        )

    async def discover(
        self,
        exploration_id: str,
        current: GeoPoint,
        *,
        position_source: str,
        categories: list[str] | None = None,
        keywords: str | None = None,
        city: str | None = None,
        force: bool = False,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> tuple[DiscoveryDecision, list[DiscoveryCandidate]]:
        """Search only when eligible, then persist new Places and discovered statuses."""
        current_wgs84 = self.transformer.convert(current, CoordinateSystem.WGS84)
        decision = self.should_search(exploration_id, current_wgs84)
        if not force and not decision.should_search:
            return decision, []
        if not force:
            attempt_time = self.now_fn()
            if not self.repository.reserve_attempt(
                exploration_id,
                now=attempt_time,
                cooldown_seconds=self.settings.cooldown_seconds,
            ):
                state = self.repository.get_session_state(exploration_id)
                remaining = 0.0
                if state and state.last_attempted_at:
                    last_attempt = state.last_attempted_at
                    if last_attempt.tzinfo is None:
                        last_attempt = last_attempt.replace(tzinfo=timezone.utc)
                    else:
                        last_attempt = last_attempt.astimezone(timezone.utc)
                    elapsed = max(0.0, (attempt_time - last_attempt).total_seconds())
                    remaining = max(0.0, self.settings.cooldown_seconds - elapsed)
                return decision.model_copy(update={
                    "should_search": False,
                    "reason": "cooldown_active",
                    "cooldown_remaining_seconds": remaining,
                }), []
        provider_categories = [item.strip() for item in (categories or []) if item.strip()]
        if not provider_categories:
            provider_categories = list(self.settings.default_categories)
        provider_request = NearbyPlacesRequest(
            center={
                "longitude": current_wgs84.longitude,
                "latitude": current_wgs84.latitude,
                "coordinate_system": CoordinateSystem.WGS84.value,
            },
            radius_m=self.settings.search_radius_m,
            categories=provider_categories,
            limit=self.settings.max_results,
        )
        response = await self.places_provider.search_nearby(
            provider_request,
            keywords=keywords,
            city=city,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        now = self.now_fn()
        batch = self.repository.add_batch(PlaceDiscoveryBatch(
            id=str(uuid4()),
            exploration_id=exploration_id,
            center_longitude=current_wgs84.longitude,
            center_latitude=current_wgs84.latitude,
            coordinate_system=CoordinateSystem.WGS84.value,
            search_radius_m=self.settings.search_radius_m,
            provider_name=response.provider_name,
            position_source=position_source,
            is_mock=response.is_mock,
            searched_at=now,
        ))
        results: list[DiscoveryCandidate] = []
        for provider_place in response.places[: self.settings.max_results]:
            if not provider_place.name.strip():
                continue
            provider_coordinates = provider_place.coordinates
            # A nearby result without usable coordinates cannot be confirmed to
            # belong to this search radius and is not a navigable discovery.
            if provider_coordinates is None:
                continue
            place_coordinates = GeoPoint(
                longitude=provider_coordinates.longitude,
                latitude=provider_coordinates.latitude,
                coordinate_system=CoordinateSystem(provider_coordinates.coordinate_system),
            )
            place_result = self.place_service.upsert(PlaceData(
                name=provider_place.name,
                city_id=city or provider_place.city_name or "unknown",
                category=PlaceCategory.OTHER,
                address=provider_place.address,
                subcategory=provider_place.category,
                coordinates=place_coordinates,
                provider_name=response.provider_name,
                provider_place_id=provider_place.provider_place_id,
                source_name=provider_place.source_name,
                source_url=provider_place.source_url,
                source_type="demo" if response.is_mock else "provider",
                verification_status=VerificationStatus.PARTIALLY_VERIFIED,
            ))
            existing = self.repository.get_discovery(exploration_id, place_result.place.id)
            if existing:
                continue
            discovery = self.repository.add_discovery(PlaceDiscovery(
                id=str(uuid4()),
                exploration_id=exploration_id,
                discovery_batch_id=batch.id,
                place_id=place_result.place.id,
                discovered_at=now,
                discovery_longitude=current_wgs84.longitude,
                discovery_latitude=current_wgs84.latitude,
                coordinate_system=CoordinateSystem.WGS84.value,
                search_radius_m=self.settings.search_radius_m,
                discovery_source=response.provider_name,
                status=DiscoveryStatus.DISCOVERED.value,
                is_new_to_user=True,
            ))
            results.append(DiscoveryCandidate(
                place_id=place_result.place.id,
                provider_place_id=provider_place.provider_place_id,
                name=place_result.place.name,
                coordinates=place_result.place.coordinates,
                source_name=response.provider_name,
                is_mock=response.is_mock,
            ))
        state = self.repository.get_session_state(exploration_id)
        if state is None:
            state = DiscoverySessionState(exploration_id=exploration_id)
            self.session.add(state)
        state.last_search_longitude = current_wgs84.longitude
        state.last_search_latitude = current_wgs84.latitude
        state.coordinate_system = CoordinateSystem.WGS84.value
        state.last_searched_at = now
        self.session.commit()
        return decision.model_copy(update={"should_search": True, "reason": "search_executed"}), results

    def update_status(self, exploration_id: str, place_id: str, status: DiscoveryStatus) -> PlaceDiscovery:
        """Change discovery state explicitly; this does not create an itinerary stop."""
        discovery = self.repository.get_discovery(exploration_id, place_id)
        if discovery is None:
            raise ApplicationError(ErrorCode.NO_RESULTS, "The place has not been discovered in this exploration.", status_code=404)
        discovery.status = status.value
        discovery.updated_at = self.now_fn()
        self.session.commit()
        self.session.refresh(discovery)
        return discovery

    def list_discoveries(self, exploration_id: str) -> list[PlaceDiscovery]:
        return self.repository.list_discoveries(exploration_id)
