"""Deterministic Geofence checks and transactional arrival progress handling."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from city_quest.core.errors import ApplicationError, ErrorCode, ProviderError
from city_quest.db.models.arrival import ArrivalEvent
from city_quest.db.models.exploration import ExplorationSession
from city_quest.db.models.itinerary import ItineraryVersion
from city_quest.db.models.place import Place
from city_quest.domain.arrivals import ArrivalEventSnapshot, ArrivalSource, ArrivalWorkflowResult
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.domain.discovery import distance_m
from city_quest.domain.exploration import ExplorationMode, ExplorationSessionSnapshot, PositionFix, PositionSource
from city_quest.domain.itinerary import ItineraryConflict, ItineraryInvariantError, StopStatus
from city_quest.repositories.arrivals import ArrivalRepository
from city_quest.repositories.explorations import ExplorationRepository
from city_quest.repositories.itineraries import ItineraryRepository
from city_quest.repositories.places import PlaceRepository
from city_quest.services.itineraries import ItineraryService
from city_quest.tools.registry import ToolExecutionError

logger = logging.getLogger(__name__)
MAX_ARRIVAL_FIX_AGE_SECONDS = 120


class GeofenceService:
    """Use Place-specific radius and WGS84 geodesic distance for arrival checks."""

    def __init__(self, transformer: CoordinateTransformer | None = None) -> None:
        self.transformer = transformer or CoordinateTransformer()

    def distance_to_place(self, position: GeoPoint, place: Place) -> float | None:
        if place.longitude is None or place.latitude is None or place.coordinate_system is None:
            return None
        current_wgs84 = self.transformer.convert(position, CoordinateSystem.WGS84)
        place_point = self.transformer.convert(GeoPoint(
            longitude=place.longitude,
            latitude=place.latitude,
            coordinate_system=CoordinateSystem(place.coordinate_system),
        ), CoordinateSystem.WGS84)
        return distance_m(current_wgs84, place_point)

    def is_inside(self, position: GeoPoint, place: Place, *, accuracy_m: float | None) -> tuple[bool, float | None]:
        distance = self.distance_to_place(position, place)
        if distance is None:
            return False, None
        # GPS uncertainty must fit inside the Place fence. Demo/manual calls
        # have no GPS error radius and use deterministic geometric distance.
        uncertainty = accuracy_m or 0
        return distance + uncertainty <= place.geofence_radius_m, distance


class ArrivalService:
    """Process only the active itinerary's next stop, with event/progress atomicity."""

    def __init__(
        self,
        session: Session,
        *,
        itinerary_workflow_factory=None,
        transformer: CoordinateTransformer | None = None,
        now_fn=None,
    ) -> None:
        self.session = session
        self.arrivals = ArrivalRepository(session)
        self.explorations = ExplorationRepository(session)
        self.itineraries = ItineraryRepository(session)
        self.itinerary_service = ItineraryService(session, now_fn=now_fn)
        self.places = PlaceRepository(session)
        self.geofence = GeofenceService(transformer)
        self.workflow_factory = itinerary_workflow_factory
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    async def process_position(
        self,
        session_id: str,
        position: PositionFix,
        *,
        is_discontinuity: bool,
        request_id: str,
        correlation_id: str,
    ) -> ArrivalWorkflowResult:
        if is_discontinuity:
            return ArrivalWorkflowResult(detected=False, reason="discontinuity_position")
        if position.source != PositionSource.DEVICE_GPS:
            return ArrivalWorkflowResult(detected=False, reason="position_source_not_gps")
        if (self.now_fn() - self._utc(position.received_at)).total_seconds() > MAX_ARRIVAL_FIX_AGE_SECONDS:
            return ArrivalWorkflowResult(detected=False, reason="position_fix_stale")
        return await self._process(
            session_id,
            position.point,
            source=ArrivalSource.DEVICE_GPS,
            accuracy_m=position.accuracy_m,
            captured_at=position.captured_at,
            request_id=request_id,
            correlation_id=correlation_id,
        )

    async def trigger_demo_manual(
        self,
        session_id: str,
        place_id: str,
        *,
        expected_revision: int,
        request_id: str,
        correlation_id: str,
    ) -> ArrivalWorkflowResult:
        exploration = self._session(session_id)
        if exploration.mode != ExplorationMode.TEACHER_DEMO.value or exploration.status != "active":
            raise ApplicationError(
                ErrorCode.INVALID_EXPLORATION_STATE,
                "Manual arrival is available only in an active teacher demo session.",
                status_code=409,
            )
        if exploration.state_revision != expected_revision:
            raise ApplicationError(
                ErrorCode.EXPLORATION_CONFLICT,
                "The exploration session changed concurrently. Reload it and retry.",
                status_code=409,
            )
        if not exploration.current_position:
            return ArrivalWorkflowResult(detected=False, reason="no_current_position")
        position = PositionFix.model_validate(exploration.current_position)
        return await self._process(
            session_id,
            position.point,
            source=ArrivalSource.DEMO_MANUAL,
            accuracy_m=None,
            captured_at=position.captured_at,
            requested_place_id=place_id,
            request_id=request_id,
            correlation_id=correlation_id,
        )

    def list_events(self, session_id: str) -> list[ArrivalEventSnapshot]:
        self._session(session_id)
        return [self._event_snapshot(event) for event in self.arrivals.list_for_session(session_id)]

    async def _process(
        self,
        session_id: str,
        point: GeoPoint,
        *,
        source: ArrivalSource,
        accuracy_m: float | None,
        captured_at: datetime,
        request_id: str,
        correlation_id: str,
        requested_place_id: str | None = None,
    ) -> ArrivalWorkflowResult:
        exploration = self._session(session_id)
        if not exploration.itinerary_id:
            return ArrivalWorkflowResult(detected=False, reason="no_itinerary_linked")
        itinerary = self.itineraries.itinerary(exploration.itinerary_id)
        trip = self.itineraries.trip(itinerary.trip_id) if itinerary else None
        if (
            itinerary is None
            or trip is None
            or itinerary.status != "active"
            or trip.status != "active"
            or trip.owner_id != exploration.owner_id
            or trip.city_id != exploration.city_id
        ):
            return ArrivalWorkflowResult(detected=False, reason="no_active_itinerary")

        current = self.itinerary_service.get_current(itinerary.id)
        if requested_place_id is not None:
            prior = self.arrivals.for_session_place(session_id, requested_place_id)
            if prior is not None:
                return ArrivalWorkflowResult(
                    detected=True,
                    reason="duplicate_arrival",
                    event=self._event_snapshot(prior, duplicate=True),
                    current_itinerary=current,
                )
        target = next(
            (stop for stop in current.stops if stop.status == StopStatus.IN_PROGRESS),
            None,
        ) or next(
            (stop for stop in current.stops if stop.status == StopStatus.PLANNED),
            None,
        )
        if target is None:
            return ArrivalWorkflowResult(
                detected=False, reason="no_pending_stop", current_itinerary=current,
            )
        if requested_place_id is not None and requested_place_id != target.place_id:
            return ArrivalWorkflowResult(
                detected=False, reason="place_is_not_current_target", current_itinerary=current,
            )

        existing_event = self.arrivals.for_session_place(session_id, target.place_id)
        if existing_event:
            return ArrivalWorkflowResult(
                detected=True,
                reason="duplicate_arrival",
                event=self._event_snapshot(existing_event, duplicate=True),
                current_itinerary=current,
            )

        place = self.places.get(target.place_id)
        if place is None or not place.is_active:
            return ArrivalWorkflowResult(
                detected=False, reason="target_place_unavailable", current_itinerary=current,
            )
        distance = None
        if source == ArrivalSource.DEVICE_GPS:
            inside, distance = self.geofence.is_inside(point, place, accuracy_m=accuracy_m)
            if not inside:
                return ArrivalWorkflowResult(
                    detected=False,
                    reason="outside_geofence" if distance is not None else "target_coordinates_unavailable",
                    current_itinerary=current,
                )

        try:
            completed = self.itinerary_service.mark_stop_completed(
                itinerary.id,
                target.place_id,
                expected_revision=current.state_revision,
                commit=False,
            )
            event = ArrivalEvent(
                id=str(uuid4()),
                exploration_session_id=session_id,
                itinerary_id=itinerary.id,
                itinerary_version_id=completed.version_id,
                place_id=target.place_id,
                source=source.value,
                status="processed",
                distance_m=distance,
                geofence_radius_m=place.geofence_radius_m,
                position_captured_at=captured_at if source == ArrivalSource.DEVICE_GPS else None,
                occurred_at=self.now_fn(),
            )
            self.arrivals.add(event)
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            existing_event = self.arrivals.for_session_place(session_id, target.place_id)
            if existing_event:
                return ArrivalWorkflowResult(
                    detected=True,
                    reason="duplicate_arrival",
                    event=self._event_snapshot(existing_event, duplicate=True),
                    current_itinerary=self.itinerary_service.get_current(itinerary.id),
                )
            raise
        except Exception:
            self.session.rollback()
            raise

        route_update = None
        route_error = None
        remaining = any(stop.status in {StopStatus.PLANNED, StopStatus.IN_PROGRESS} for stop in completed.stops)
        if remaining and self.workflow_factory is not None:
            try:
                route_update = await self.workflow_factory(self.session).propose_route_update_after_arrival(
                    itinerary.id,
                    target.place_id,
                    expected_revision=completed.state_revision,
                    request_id=request_id,
                    correlation_id=correlation_id,
                )
            except ProviderError as error:
                route_error = error.code.value
            except ToolExecutionError as error:
                provider_error = error.__cause__
                route_error = provider_error.code.value if isinstance(provider_error, ProviderError) else error.code.value
            except (ItineraryConflict, ItineraryInvariantError):
                logger.exception(
                    "Arrival was processed but remaining route proposal failed",
                    extra={"correlation_id": correlation_id, "error_code": "route_proposal_rejected"},
                )
                route_error = "route_proposal_rejected"
            except Exception:
                logger.exception(
                    "Arrival was processed but route Provider/workflow failed",
                    extra={"correlation_id": correlation_id, "error_code": "route_update_failed"},
                )
                route_error = ErrorCode.PROVIDER_UNAVAILABLE.value
        elif remaining:
            route_error = ErrorCode.PROVIDER_NOT_CONFIGURED.value

        return ArrivalWorkflowResult(
            detected=True,
            reason="arrival_processed",
            event=self._event_snapshot(event),
            current_itinerary=completed,
            route_update=route_update,
            route_update_error_code=route_error,
        )

    def _session(self, session_id: str) -> ExplorationSession:
        row = self.explorations.get(session_id)
        if row is None:
            raise ApplicationError(
                ErrorCode.EXPLORATION_NOT_FOUND,
                "The exploration session does not exist.",
                status_code=404,
            )
        return row

    @staticmethod
    def _event_snapshot(event: ArrivalEvent, *, duplicate: bool = False) -> ArrivalEventSnapshot:
        return ArrivalEventSnapshot(
            event_id=event.id,
            exploration_session_id=event.exploration_session_id,
            itinerary_id=event.itinerary_id,
            itinerary_version_id=event.itinerary_version_id,
            place_id=event.place_id,
            source=ArrivalSource(event.source),
            status=event.status,
            distance_m=event.distance_m,
            geofence_radius_m=event.geofence_radius_m,
            position_captured_at=event.position_captured_at,
            occurred_at=event.occurred_at,
            duplicate=duplicate,
        )

    @staticmethod
    def _utc(value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
