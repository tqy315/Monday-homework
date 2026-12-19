"""Deterministic stop insertion using provider-measured walking route legs."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.db.models.itinerary import ItineraryStop, ItineraryVersion, RouteSegment
from city_quest.db.models.place import Place
from city_quest.domain.coordinates import CoordinateSystem
from city_quest.domain.itinerary import (
    ItineraryInvariantError,
    ItinerarySnapshot,
    RouteSegmentSpec,
    StopSpec,
    StopStatus,
)
from city_quest.providers.contracts import Coordinates, RouteRequest, RouteResponse
from city_quest.providers.routing.base import RoutingProvider


@dataclass(frozen=True)
class PlannedItinerary:
    """A complete proposed stop order and the measured legs supporting it."""

    stops: list[StopSpec]
    route_segments: list[RouteSegmentSpec]
    total_distance_m: float
    total_duration_s: float
    is_mock: bool


class RoutePlanningService:
    """Fetch walking routes and insert after the last position-protected stop.

    This simple insertion point preserves the relative order of existing
    places and keeps every position-protected stop at its exact sequence number.
    It limits each replan to one complete candidate route measurement.
    """

    def __init__(
        self,
        session: Session,
        provider: RoutingProvider,
        *,
        calculate_route: Callable[..., Awaitable[RouteResponse]] | None = None,
    ) -> None:
        self.session = session
        self.provider = provider
        self.calculate_route = calculate_route or provider.calculate_route
        self._reused_route_pairs_by_task: dict[str, set[tuple[str, str]]] = {}

    async def plan_initial(
        self,
        place_ids: list[str],
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> PlannedItinerary:
        if not place_ids or len(place_ids) != len(set(place_ids)):
            raise ItineraryInvariantError("Initial route planning requires distinct user-selected places")
        stops = [StopSpec(place_id=place_id, original_user_selection=True) for place_id in place_ids]
        return await self._measure_order(
            stops, request_id=request_id, correlation_id=correlation_id, task_id=task_id,
        )

    async def plan_addition(
        self,
        itinerary_id: str,
        place_id: str,
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> PlannedItinerary:
        version = self.session.scalar(select(ItineraryVersion).where(
            ItineraryVersion.itinerary_id == itinerary_id,
            ItineraryVersion.status == "active",
        ))
        if version is None:
            raise ItineraryInvariantError("The itinerary has no active version")
        current_rows = list(self.session.scalars(select(ItineraryStop).where(
            ItineraryStop.itinerary_version_id == version.id,
        ).order_by(ItineraryStop.sequence_number)))
        if any(row.place_id == place_id for row in current_rows):
            raise ItineraryInvariantError("The selected place is already in the itinerary")
        original = [self._to_spec(row) for row in current_rows]
        fixed_positions = {
            index for index, stop in enumerate(original)
            if stop.is_locked or stop.status in {StopStatus.COMPLETED, StopStatus.IN_PROGRESS}
        }
        insertion = max(fixed_positions, default=-1) + 1
        order = [*original[:insertion], StopSpec(place_id=place_id), *original[insertion:]]
        if any(order[index].place_id != original[index].place_id for index in fixed_positions):
            raise ItineraryInvariantError("No insertion position satisfies protected stop positions")
        existing_route_rows = list(self.session.scalars(select(RouteSegment).where(
            RouteSegment.itinerary_version_id == version.id,
        ).order_by(RouteSegment.sequence_number)))
        original_by_sequence = {index + 1: stop.place_id for index, stop in enumerate(original)}
        preserved_segments = []
        for row in existing_route_rows:
            from_place_id = original_by_sequence.get(row.sequence_number)
            to_place_id = original_by_sequence.get(row.sequence_number + 1)
            if from_place_id is None or to_place_id is None:
                continue
            if row.geometry is None or row.distance_m is None or row.duration_s is None or not row.coordinate_system or not row.provider_name:
                continue
            preserved_segments.append(RouteSegmentSpec(
                from_place_id=from_place_id,
                to_place_id=to_place_id,
                travel_mode="walking",
                distance_m=row.distance_m,
                duration_s=row.duration_s,
                geometry=[Coordinates.model_validate(point) for point in row.geometry],
                coordinate_system=row.coordinate_system,
                provider_name=row.provider_name,
                is_mock=row.is_mock,
            ))
        protected_ids = {
            stop.place_id for stop in original
            if stop.is_locked or stop.status in {StopStatus.COMPLETED, StopStatus.IN_PROGRESS}
        }
        self._reused_route_pairs_by_task[task_id] = {
            (segment.from_place_id, segment.to_place_id)
            for segment in preserved_segments
            if segment.from_place_id in protected_ids and segment.to_place_id in protected_ids
        }
        return await self._measure_order(
            order,
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=task_id,
            protected_place_ids={stop.place_id for stop in original if stop.is_locked or stop.status in {StopStatus.COMPLETED, StopStatus.IN_PROGRESS}},
            preserved_route_segments=preserved_segments,
        )

    def reused_route_pairs_for_task(self, task_id: str) -> set[tuple[str, str]]:
        return set(self._reused_route_pairs_by_task.get(task_id, set()))

    async def plan_remaining(
        self,
        current: ItinerarySnapshot,
        anchor_place_id: str,
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> PlannedItinerary:
        """Preserve completed-prefix legs and remeasure only legs after arrival."""
        order = list(current.stops)
        anchor_index = next(
            (index for index, stop in enumerate(order) if stop.place_id == anchor_place_id),
            None,
        )
        if anchor_index is None:
            raise ItineraryInvariantError("The arrival anchor is not part of the active itinerary.")
        if any(stop.status == StopStatus.PLANNED for stop in order[:anchor_index]):
            raise ItineraryInvariantError(
                "Unfinished stops precede the completed arrival anchor; a safe remaining-route update is impossible.",
            )
        places = self._places([stop.place_id for stop in order])
        retained = {
            leg.sequence_number: RouteSegmentSpec(
                from_place_id=leg.from_place_id,
                to_place_id=leg.to_place_id,
                travel_mode="walking",
                distance_m=leg.distance_m,
                duration_s=leg.duration_s,
                geometry=leg.geometry or [],
                coordinate_system=leg.coordinate_system or "WGS84",
                provider_name=leg.provider_name or "unknown",
                is_mock=leg.is_mock,
            )
            for leg in current.route_segments
            if leg.sequence_number <= anchor_index
            and leg.geometry
            and leg.distance_m is not None
            and leg.duration_s is not None
            and leg.coordinate_system
            and leg.provider_name
        }
        legs: list[RouteSegmentSpec] = []
        total_distance = 0.0
        total_duration = 0.0
        is_mock = False
        for pair_index, (origin, destination) in enumerate(zip(order, order[1:])):
            sequence = pair_index + 1
            if pair_index < anchor_index:
                retained_leg = retained.get(sequence)
                if retained_leg is None:
                    raise ItineraryInvariantError(
                        "A completed itinerary leg is missing provider geometry and cannot be safely preserved.",
                    )
                legs.append(retained_leg)
                total_distance += retained_leg.distance_m
                total_duration += retained_leg.duration_s
                is_mock = is_mock or retained_leg.is_mock
                continue

            origin_place = places[origin.place_id]
            destination_place = places[destination.place_id]
            if origin_place.longitude is None or origin_place.latitude is None or destination_place.longitude is None or destination_place.latitude is None:
                raise ItineraryInvariantError("Walking route planning requires coordinates for every selected place")
            response = await self.calculate_route(
                RouteRequest(
                    origin=Coordinates(
                        longitude=origin_place.longitude, latitude=origin_place.latitude,
                        coordinate_system=origin_place.coordinate_system or CoordinateSystem.WGS84.value,
                    ),
                    destination=Coordinates(
                        longitude=destination_place.longitude, latitude=destination_place.latitude,
                        coordinate_system=destination_place.coordinate_system or CoordinateSystem.WGS84.value,
                    ),
                    travel_mode="walking",
                ),
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task_id,
            )
            leg = self._route_spec(origin.place_id, destination.place_id, response)
            legs.append(leg)
            total_distance += leg.distance_m
            total_duration += leg.duration_s
            is_mock = is_mock or leg.is_mock
        return PlannedItinerary(order, legs, total_distance, total_duration, is_mock)

    async def _measure_order(
        self,
        stops: list[StopSpec],
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
        protected_place_ids: set[str] | None = None,
        preserved_route_segments: list[RouteSegmentSpec] | None = None,
    ) -> PlannedItinerary:
        places = self._places([stop.place_id for stop in stops])
        protected_ids = protected_place_ids or set()
        preserved_by_pair = {
            (segment.from_place_id, segment.to_place_id): segment
            for segment in (preserved_route_segments or [])
        }
        legs: list[RouteSegmentSpec] = []
        total_distance = 0.0
        total_duration = 0.0
        is_mock = False
        for origin, destination in zip(stops, stops[1:]):
            preserved = preserved_by_pair.get((origin.place_id, destination.place_id))
            is_protected_leg = (
                origin.place_id in protected_ids
                and destination.place_id in protected_ids
            )
            if is_protected_leg and preserved is None:
                raise ItineraryInvariantError(
                    "A visited route leg is missing complete Provider evidence and cannot be recalculated."
                )
            if is_protected_leg:
                legs.append(preserved)
                total_distance += preserved.distance_m
                total_duration += preserved.duration_s
                is_mock = is_mock or preserved.is_mock
                continue
            origin_place = places[origin.place_id]
            destination_place = places[destination.place_id]
            if origin_place.longitude is None or origin_place.latitude is None or destination_place.longitude is None or destination_place.latitude is None:
                raise ItineraryInvariantError("Walking route planning requires coordinates for every selected place")
            origin_coordinates = Coordinates(
                longitude=origin_place.longitude, latitude=origin_place.latitude,
                coordinate_system=origin_place.coordinate_system or CoordinateSystem.WGS84.value,
            )
            destination_coordinates = Coordinates(
                longitude=destination_place.longitude, latitude=destination_place.latitude,
                coordinate_system=destination_place.coordinate_system or CoordinateSystem.WGS84.value,
            )
            response = await self.calculate_route(
                RouteRequest(origin=origin_coordinates, destination=destination_coordinates, travel_mode="walking"),
                request_id=request_id, correlation_id=correlation_id, task_id=task_id,
            )
            legs.append(self._route_spec(origin.place_id, destination.place_id, response))
            total_distance += response.distance_m or 0
            total_duration += response.duration_s or 0
            is_mock = is_mock or response.is_mock
        return PlannedItinerary(stops, legs, total_distance, total_duration, is_mock)

    def _places(self, place_ids: list[str]) -> dict[str, Place]:
        rows = list(self.session.scalars(select(Place).where(
            Place.id.in_(place_ids), Place.is_active.is_(True),
        )))
        found = {row.id: row for row in rows}
        if set(found) != set(place_ids):
            raise ItineraryInvariantError("Every selected itinerary place must be active")
        return found

    @staticmethod
    def _route_spec(from_place_id: str, to_place_id: str, route: RouteResponse) -> RouteSegmentSpec:
        if route.route_status != "available" or route.distance_m is None or route.duration_s is None:
            raise ProviderError(
                route.provider_name, ErrorCode.ROUTE_NOT_FOUND,
                "A measured walking route with distance and duration is required.", status_code=422,
            )
        if route.geometry_status != "available" or route.geometry is None or len(route.geometry) < 2:
            raise ProviderError(
                route.provider_name, ErrorCode.INVALID_PROVIDER_RESPONSE,
                "A walking route with valid geometry is required for itinerary planning.", status_code=502,
            )
        coordinate_systems = {point.coordinate_system for point in route.geometry}
        if len(coordinate_systems) != 1:
            raise ProviderError(
                route.provider_name, ErrorCode.INVALID_PROVIDER_RESPONSE,
                "Walking route geometry must use one coordinate system.", status_code=502,
            )
        return RouteSegmentSpec(
            from_place_id=from_place_id, to_place_id=to_place_id,
            distance_m=route.distance_m, duration_s=route.duration_s,
            geometry=route.geometry, coordinate_system=next(iter(coordinate_systems)),
            provider_name=route.provider_name, is_mock=route.is_mock,
        )

    @staticmethod
    def _to_spec(row: ItineraryStop) -> StopSpec:
        from city_quest.domain.itinerary import SelectionSource

        return StopSpec(
            place_id=row.place_id, status=StopStatus(row.status), is_locked=row.is_locked,
            original_user_selection=row.original_user_selection,
            selection_source=SelectionSource(row.selection_source),
            arrival_time_estimate=row.arrival_time_estimate,
            visit_duration_estimate_min=row.visit_duration_estimate_min,
            route_distance_from_previous_m=row.route_distance_from_previous_m,
            route_duration_from_previous_min=row.route_duration_from_previous_min,
            added_by=row.added_by, completed_at=row.completed_at,
        )
