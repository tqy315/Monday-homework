"""F3 Geofence, arrival idempotency, progress, and route candidate workflow."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from city_quest.agents.routes import ItinerarySuperAgent
from city_quest.core.config import Settings
from city_quest.db.models.arrival import ArrivalEvent
from city_quest.db.models.itinerary import ItineraryVersion
from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.exploration import (
    CreateExplorationRequest,
    DevicePositionUpdate,
    ExplorationMode,
    PositionSource,
)
from city_quest.domain.itinerary import StopStatus, VersionStatus
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType
from city_quest.providers.contracts import Coordinates, RouteResponse, RouteStep
from city_quest.providers.places.base import UnconfiguredPlacesProvider
from city_quest.services.exploration_tracking import ExplorationTrackingService
from city_quest.services.itineraries import ItineraryService
from city_quest.services.places import PlaceService
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.registry import ToolRegistry


def _settings(path: Path) -> Settings:
    return Settings(
        _env_file=None, app_env="test", database_url=f"sqlite:///{path.as_posix()}",
        llm_provider="none", routing_provider="none", demo_move_step_m=10,
    )


class MockRoutingProvider:
    name = "f3_explicit_mock_routing"
    is_mock = True

    async def calculate_route(self, request, *, request_id=None, correlation_id=None):
        distance = 640.0
        geometry = [request.origin, request.destination]
        return RouteResponse(
            origin=request.origin,
            destination=request.destination,
            travel_mode="walking",
            distance_m=distance,
            duration_s=520,
            geometry=geometry,
            geometry_status="available",
            segments=[RouteStep(
                sequence_number=1, instruction="Mock route between selected places",
                distance_m=distance, duration_s=520, geometry=geometry,
            )],
            provider_name=self.name,
            route_status="available",
            is_mock=True,
        )


def _make_places(session: Session, *, second: bool = True) -> tuple[list[str], list[GeoPoint]]:
    points = [
        GeoPoint(longitude=112.9388, latitude=28.2282, coordinate_system="WGS84"),
        GeoPoint(longitude=112.9488, latitude=28.2282, coordinate_system="WGS84"),
    ]
    ids = []
    for index, point in enumerate(points[:2 if second else 1]):
        result = PlaceService(session).upsert(PlaceData(
            name=f"F3 arrival place {index}",
            city_id="changsha",
            category=PlaceCategory.CULTURAL_SITE,
            coordinates=point,
            provider_name="f3_explicit_fixture",
            provider_place_id=f"f3-{uuid4()}",
            source_name="explicit F3 test fixture",
            source_type=PlaceSourceType.DEMO,
            geofence_radius_m=100,
        ))
        ids.append(result.place.id)
    return ids, points[: len(ids)]


def _workflow_factory(session: Session):
    return ItinerarySuperAgent(
        session,
        provider=MockRoutingProvider(),
        registry=ToolRegistry(),
        skill_loader=SkillsLoader(),
    )


def _tracking(session: Session, path: Path) -> ExplorationTrackingService:
    return ExplorationTrackingService(
        session,
        _settings(path),
        UnconfiguredPlacesProvider(),
        itinerary_workflow_factory=_workflow_factory,
    )


def test_arrival_migration_creates_event_table_and_session_itinerary_link(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        inspector = inspect(engine)
        assert "arrival_events" in inspector.get_table_names()
        assert "itinerary_id" in {column["name"] for column in inspector.get_columns("exploration_sessions")}
    finally:
        engine.dispose()


def test_gps_geofence_completes_only_current_stop_and_proposes_confirmable_remaining_route(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        place_ids, points = _make_places(session)
        itinerary_service = ItineraryService(session)
        initial = itinerary_service.create_trip(
            owner_id="user-1", city_id="changsha", title="F3 demo",
            selected_place_ids=place_ids,
        )
        tracking = _tracking(session, migrated_database)
        exploration = tracking.create(CreateExplorationRequest(
            owner_id="user-1", city_id="changsha", mode=ExplorationMode.NORMAL,
            itinerary_id=initial.itinerary_id,
        ))

        location = asyncio.run(tracking.update_device_position(
            exploration.session_id,
            DevicePositionUpdate(
                point=points[0], accuracy_m=5,
                captured_at=datetime.now(timezone.utc),
                expected_revision=1,
            ),
            request_id="f3-position-1", correlation_id="f3-position-1",
        ))
        assert location.arrival_summary is not None
        arrival = location.arrival_summary
        assert arrival["detected"] is True
        assert arrival["event"]["source"] == "device_gps"
        assert arrival["event"]["distance_m"] < 1
        assert arrival["current_itinerary"]["version_number"] == 2
        assert arrival["current_itinerary"]["stops"][0]["status"] == StopStatus.COMPLETED.value
        assert arrival["route_update"]["candidate"]["status"] == VersionStatus.CANDIDATE.value
        assert arrival["route_update"]["candidate"]["route_segments"][0]["is_mock"] is True

        # Arrival changed the accepted progress snapshot, but the route proposal waits for user action.
        assert itinerary_service.get_current(initial.itinerary_id).version_number == 2
        candidate_revision = arrival["route_update"]["candidate"]["state_revision"]
        accepted = itinerary_service.accept(
            initial.itinerary_id, actor_id="user-1", expected_revision=candidate_revision,
        )
        assert accepted.version_number == 3
        assert accepted.stops[0].status == StopStatus.COMPLETED
        assert accepted.route_segments[0].provider_name == MockRoutingProvider.name
        assert session.scalar(select(ArrivalEvent).where(
            ArrivalEvent.exploration_session_id == exploration.session_id,
            ArrivalEvent.place_id == place_ids[0],
        )) is not None
    finally:
        session.close()
        engine.dispose()


def test_outside_discontinuity_and_non_target_positions_do_not_complete_stops(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        place_ids, points = _make_places(session)
        initial = ItineraryService(session).create_trip(
            owner_id="user-1", city_id="changsha", title="F3 fences",
            selected_place_ids=place_ids,
        )
        tracking = _tracking(session, migrated_database)
        exploration = tracking.create(CreateExplorationRequest(
            owner_id="user-1", city_id="changsha", mode=ExplorationMode.NORMAL,
            itinerary_id=initial.itinerary_id,
        ))
        far = GeoPoint(longitude=121.4737, latitude=31.2304, coordinate_system="WGS84")
        outside = asyncio.run(tracking.update_device_position(
            exploration.session_id,
            DevicePositionUpdate(point=far, accuracy_m=5,
                                 captured_at=datetime.now(timezone.utc),
                                 expected_revision=1),
            request_id="f3-outside", correlation_id="f3-outside",
        ))
        assert outside.arrival_summary["reason"] == "outside_geofence"
        assert ItineraryService(session).get_current(initial.itinerary_id).stops[0].status == StopStatus.PLANNED

        jump = asyncio.run(tracking.update_device_position(
            exploration.session_id,
            DevicePositionUpdate(point=points[0], accuracy_m=5,
                                 captured_at=datetime.now(timezone.utc),
                                 expected_revision=outside.state_revision),
            request_id="f3-jump", correlation_id="f3-jump",
        ))
        assert jump.arrival_summary["reason"] == "discontinuity_position"
        assert ItineraryService(session).get_current(initial.itinerary_id).stops[0].status == StopStatus.PLANNED

    finally:
        session.close()
        engine.dispose()


def test_manual_demo_arrival_is_explicit_and_duplicate_is_idempotent(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        place_ids, points = _make_places(session, second=False)
        initial = ItineraryService(session).create_trip(
            owner_id="teacher-1", city_id="changsha", title="manual demo",
            selected_place_ids=place_ids,
        )
        tracking = _tracking(session, migrated_database)
        exploration = tracking.create(CreateExplorationRequest(
            owner_id="teacher-1", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=points[0], itinerary_id=initial.itinerary_id,
        ))
        wrong_place = asyncio.run(tracking.trigger_manual_arrival(
            exploration.session_id, "not-the-current-stop", expected_revision=exploration.state_revision,
            request_id="manual-wrong", correlation_id="manual-wrong",
        ))
        assert wrong_place.reason == "place_is_not_current_target"
        first = asyncio.run(tracking.trigger_manual_arrival(
            exploration.session_id, place_ids[0], expected_revision=exploration.state_revision,
            request_id="manual-1", correlation_id="manual-1",
        ))
        assert first.detected is True
        assert first.event.source.value == "demo_manual"
        assert first.route_update is None
        duplicate = asyncio.run(tracking.trigger_manual_arrival(
            exploration.session_id, place_ids[0], expected_revision=exploration.state_revision,
            request_id="manual-2", correlation_id="manual-2",
        ))
        assert duplicate.reason == "duplicate_arrival"
        assert duplicate.event.duplicate is True
        assert len(tracking.list_arrivals(exploration.session_id)) == 1
    finally:
        session.close()
        engine.dispose()


def test_rest_arrival_response_and_read_only_place_itinerary_data(migrated_database: Path) -> None:
    from fastapi.testclient import TestClient

    from city_quest.main import create_app

    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        place_ids, points = _make_places(session, second=True)
        initial = ItineraryService(session).create_trip(
            owner_id="user-api", city_id="changsha", title="API arrival",
            selected_place_ids=place_ids,
        )
    finally:
        session.close()
        engine.dispose()

    with TestClient(create_app(_settings(migrated_database))) as client:
        created = client.post("/api/v1/explorations", json={
            "owner_id": "user-api", "city_id": "changsha", "mode": "normal",
            "itinerary_id": initial.itinerary_id,
        })
        assert created.status_code == 201
        update = client.post(
            f"/api/v1/explorations/{created.json()['session_id']}/position",
            json={
                "point": points[0].model_dump(mode="json"),
                "accuracy_m": 3,
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "expected_revision": 1,
            },
            headers={"X-Request-ID": "f3-arrival-api"},
        )
        assert update.status_code == 200
        assert update.headers["X-Request-ID"] == "f3-arrival-api"
        assert update.json()["arrival_summary"]["detected"] is True
        assert update.json()["arrival_summary"]["event"]["source"] == "device_gps"
        assert update.json()["arrival_summary"]["route_update_error_code"] == "provider_not_configured"

        events = client.get(f"/api/v1/explorations/{created.json()['session_id']}/arrivals")
        assert events.status_code == 200
        assert len(events.json()) == 1
        place_response = client.get(f"/api/v1/places/{place_ids[0]}")
        itinerary_response = client.get(f"/api/v1/itineraries/{initial.itinerary_id}")
        assert place_response.status_code == 200
        assert itinerary_response.status_code == 200
        assert itinerary_response.json()["stops"][0]["status"] == "completed"
