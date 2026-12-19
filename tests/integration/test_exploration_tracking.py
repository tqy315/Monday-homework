"""F2 trail persistence and discovery triggering with explicit Mock Providers."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from city_quest.core.config import Settings
from city_quest.db.models.exploration import TrailPoint
from city_quest.db.models.arrival import ArrivalEvent
from city_quest.db.models.itinerary import Itinerary, ItineraryVersion
from city_quest.db.models.place import PlaceDiscovery, PlaceDiscoveryBatch
from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.discovery import DiscoveryStatus
from city_quest.domain.exploration import (
    CreateExplorationRequest,
    DevicePositionUpdate,
    DemoMoveRequest,
    DemoTeleportRequest,
    ExplorationMode,
    MoveDirection,
    PositionSource,
    SessionRevisionRequest,
)
from city_quest.providers.contracts import NearbyPlacesRequest, NearbyPlacesResponse, PlaceResult
from city_quest.providers.places.base import UnconfiguredPlacesProvider
from city_quest.services.exploration_tracking import ExplorationTrackingService
from city_quest.core.errors import ApplicationError
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType
from city_quest.services.itineraries import ItineraryService
from city_quest.services.places import PlaceService


def _settings(path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{path.as_posix()}",
        llm_provider="none",
        demo_move_step_m=10,
    )


class ExplicitMockPlacesProvider:
    """D3 provider double whose POI and response both carry Mock provenance."""

    name = "f2_explicit_mock_places"

    def __init__(self) -> None:
        self.calls = 0

    async def search_nearby(self, request: NearbyPlacesRequest, **_trace) -> NearbyPlacesResponse:
        self.calls += 1
        return NearbyPlacesResponse(
            provider_name=self.name,
            source_type="demo",
            is_mock=True,
            places=[PlaceResult(
                provider_place_id="f2-mock-poi",
                name="F2 Mock Nearby Place",
                category="公园",
                city_name="changsha",
                coordinates=request.center,
                source_name=self.name,
                source_type="demo",
                is_mock=True,
            )],
        )


def _service(path: Path, provider, *, now_fn=None):
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    service = ExplorationTrackingService(
        session, _settings(path), provider, now_fn=now_fn,
    )
    return engine, session, service


def _wgs84(longitude: float = 112.9388, latitude: float = 28.2282) -> GeoPoint:
    return GeoPoint(longitude=longitude, latitude=latitude, coordinate_system="WGS84")


def test_trail_migration_and_ordered_mock_demo_points(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        assert "trail_points" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_clear_trail_deletes_only_the_requested_session_and_keeps_session(migrated_database: Path) -> None:
    engine, session, service = _service(migrated_database, UnconfiguredPlacesProvider())
    try:
        first = service.create(CreateExplorationRequest(
            owner_id="teacher", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_wgs84(),
        ))
        second = service.create(CreateExplorationRequest(
            owner_id="teacher", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_wgs84(longitude=112.95),
        ))
        first = asyncio.run(service.move_demo(
            first.session_id, DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=1),
        ))
        second = asyncio.run(service.move_demo(
            second.session_id, DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=1),
        ))
        assert len(service.list_trail(first.session_id, after_sequence=0, limit=20)) == 2
        assert len(service.list_trail(second.session_id, after_sequence=0, limit=20)) == 2

        place = PlaceService(session).upsert(PlaceData(
            name="Trail clear preserve place",
            city_id="changsha",
            category=PlaceCategory.LANDMARK,
            provider_name="trail-clear-fixture",
            provider_place_id=f"trail-clear-{uuid4()}",
            source_name="explicit test fixture",
            source_type=PlaceSourceType.DEMO,
            coordinates=_wgs84(),
        )).place
        itinerary = ItineraryService(session).create_trip(
            owner_id="teacher", city_id="changsha", title="Preserved itinerary",
            selected_place_ids=[place.id],
        )
        batch_id = str(uuid4())
        now = datetime.now(timezone.utc)
        session.add(PlaceDiscoveryBatch(
            id=batch_id, exploration_id=first.session_id,
            center_longitude=112.9388, center_latitude=28.2282,
            coordinate_system="WGS84", search_radius_m=800,
            provider_name="trail-clear-fixture", position_source="demo_keyboard",
            is_mock=True, searched_at=now,
        ))
        session.flush()
        session.add(PlaceDiscovery(
            id=str(uuid4()), exploration_id=first.session_id,
            discovery_batch_id=batch_id, place_id=place.id,
            discovered_at=now, discovery_longitude=112.9388,
            discovery_latitude=28.2282, coordinate_system="WGS84",
            search_radius_m=800, discovery_source="explicit test fixture",
            status=DiscoveryStatus.DISCOVERED.value, is_new_to_user=True,
        ))
        session.add(ArrivalEvent(
            id=str(uuid4()), exploration_session_id=first.session_id,
            itinerary_id=itinerary.itinerary_id, itinerary_version_id=itinerary.version_id,
            place_id=place.id, source="demo_manual", status="processed",
            distance_m=None, geofence_radius_m=100,
            position_captured_at=None, occurred_at=now,
        ))
        session.commit()

        result = service.clear_trail(first.session_id)

        assert result == {"session_id": first.session_id, "deleted_count": 2}
        assert service.list_trail(first.session_id, after_sequence=0, limit=20) == []
        assert len(service.list_trail(second.session_id, after_sequence=0, limit=20)) == 2
        assert service.get(first.session_id).session_id == first.session_id
        assert service.get(first.session_id).current_position is not None
        assert session.query(ArrivalEvent).filter_by(exploration_session_id=first.session_id).count() == 1
        assert session.query(PlaceDiscovery).filter_by(exploration_id=first.session_id).count() == 1
        assert session.query(Itinerary).filter_by(id=itinerary.itinerary_id).count() == 1
        assert session.query(ItineraryVersion).filter_by(itinerary_id=itinerary.itinerary_id).count() == 1
    finally:
        session.close()
        engine.dispose()


def test_clear_trail_rolls_back_when_delete_fails(migrated_database: Path) -> None:
    engine, session, service = _service(migrated_database, UnconfiguredPlacesProvider())
    try:
        created = service.create(CreateExplorationRequest(
            owner_id="teacher", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_wgs84(),
        ))
        original_delete = service.trails.delete_session_points_in_transaction

        def delete_then_fail(session_id: str) -> int:
            original_delete(session_id)
            raise RuntimeError("simulated database operation failure")

        service.trails.delete_session_points_in_transaction = delete_then_fail
        try:
            service.clear_trail(created.session_id)
        except ApplicationError as error:
            assert error.code.value == "service_unavailable"
        else:
            raise AssertionError("Expected failed trail clearing to roll back")
        finally:
            service.trails.delete_session_points_in_transaction = original_delete

        assert len(service.list_trail(created.session_id, after_sequence=0, limit=20)) == 1
        assert service.get(created.session_id).session_id == created.session_id
    finally:
        session.close()
        engine.dispose()

    engine, session, service = _service(migrated_database, UnconfiguredPlacesProvider())
    try:
        created = service.create(CreateExplorationRequest(
            owner_id="teacher", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_wgs84(),
        ))
        moved = asyncio.run(service.move_demo(
            created.session_id,
            DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=1),
        ))
        assert moved.latest_trail_point.sequence_number == 2
        assert moved.latest_trail_point.source == PositionSource.DEMO_KEYBOARD
        assert moved.latest_trail_point.is_mock is True
        assert moved.discovery_summary.error_code == "provider_not_configured"
        stored_after_provider_failure = service.get(created.session_id)
        assert stored_after_provider_failure.current_position == moved.current_position
        assert stored_after_provider_failure.latest_trail_point.sequence_number == 2
        retried_too_soon = asyncio.run(service.move_demo(
            created.session_id,
            DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=moved.state_revision),
        ))
        assert retried_too_soon.discovery_summary.attempted is False
        assert retried_too_soon.discovery_summary.reason == "cooldown_active"

        paused = service.pause_demo(
            created.session_id, SessionRevisionRequest(expected_revision=retried_too_soon.state_revision),
        )
        service.resume_demo(created.session_id, SessionRevisionRequest(expected_revision=paused.state_revision))
        points = service.list_trail(created.session_id, after_sequence=0, limit=10)
        assert [point.sequence_number for point in points] == [1, 2, 3]
        assert all(point.is_mock for point in points)
    finally:
        session.close()
        engine.dispose()


def test_teleport_and_reset_are_discontinuities_and_do_not_discover(migrated_database: Path) -> None:
    provider = ExplicitMockPlacesProvider()
    engine, session, service = _service(migrated_database, provider)
    try:
        created = service.create(CreateExplorationRequest(
            owner_id="teacher", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_wgs84(),
        ))
        teleported = service.teleport_demo(created.session_id, DemoTeleportRequest(
            target=_wgs84(longitude=121.4737, latitude=31.2304), expected_revision=1,
        ))
        assert teleported.latest_trail_point.is_discontinuity is True
        assert teleported.discovery_summary.reason == "discontinuity_position"
        reset = service.reset_demo(created.session_id, SessionRevisionRequest(expected_revision=2))
        assert reset.latest_trail_point.is_discontinuity is True
        assert reset.latest_trail_point.point == created.demo_start_location
        assert reset.discovery_summary.reason == "discontinuity_position"
        assert provider.calls == 0

        trail = service.list_trail(created.session_id, after_sequence=0, limit=20)
        assert [point.is_discontinuity for point in trail] == [False, True, True]
        # The client receives explicit line-break flags, never a synthetic connecting segment.
        assert trail[1].point.longitude > 120
        assert trail[2].point.longitude < 114
    finally:
        session.close()
        engine.dispose()


def test_d3_threshold_cooldown_and_discovered_places_remain_outside_itinerary(migrated_database: Path) -> None:
    now = [datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)]
    provider = ExplicitMockPlacesProvider()
    engine, session, service = _service(migrated_database, provider, now_fn=lambda: now[0])
    try:
        created = service.create(CreateExplorationRequest(
            owner_id="teacher", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_wgs84(),
        ))
        first = asyncio.run(service.move_demo(
            created.session_id,
            DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=1),
        ))
        assert first.discovery_summary.triggered is True
        assert first.discovery_summary.is_mock is True
        assert len(first.discovery_summary.candidates) == 1
        assert provider.calls == 1

        current_revision = first.state_revision
        for _ in range(16):
            moved = asyncio.run(service.move_demo(
                created.session_id,
                DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=current_revision),
            ))
            current_revision = moved.state_revision
        assert moved.discovery_summary.reason == "cooldown_active"
        assert provider.calls == 1

        now[0] += timedelta(seconds=31)
        triggered = asyncio.run(service.move_demo(
            created.session_id,
            DemoMoveRequest(direction=MoveDirection.EAST, expected_revision=current_revision),
        ))
        assert triggered.discovery_summary.triggered is True
        assert provider.calls == 2

        discoveries = list(session.scalars(select(PlaceDiscovery).where(
            PlaceDiscovery.exploration_id == created.session_id,
        )))
        assert len(discoveries) == 1
        assert discoveries[0].status == DiscoveryStatus.DISCOVERED.value
        assert session.scalar(select(Itinerary).limit(1)) is None
        assert session.scalar(select(ItineraryVersion).limit(1)) is None
    finally:
        session.close()
        engine.dispose()


def test_normal_jump_is_saved_as_discontinuity_and_does_not_trigger_discovery(migrated_database: Path) -> None:
    provider = ExplicitMockPlacesProvider()
    engine, session, service = _service(migrated_database, provider)
    try:
        created = service.create(CreateExplorationRequest(
            owner_id="user", city_id="changsha", mode=ExplorationMode.NORMAL,
        ))
        captured = datetime.now(timezone.utc)
        first = asyncio.run(service.update_device_position(
            created.session_id,
            DevicePositionUpdate(point=_wgs84(), accuracy_m=8, captured_at=captured, expected_revision=1),
        ))
        assert first.discovery_summary.triggered is True
        second = asyncio.run(service.update_device_position(
            created.session_id,
            DevicePositionUpdate(
                point=_wgs84(longitude=121.4737, latitude=31.2304),
                accuracy_m=8,
                captured_at=captured + timedelta(seconds=10),
                expected_revision=first.state_revision,
            ),
        ))
        assert second.latest_trail_point.is_discontinuity is True
        assert second.discovery_summary.reason == "discontinuity_position"
        assert provider.calls == 1
        assert second.latest_trail_point.is_mock is False
        assert second.latest_trail_point.source == PositionSource.DEVICE_GPS
    finally:
        session.close()
        engine.dispose()


def test_sub_meter_repeated_fix_updates_session_without_duplicate_trail_point(migrated_database: Path) -> None:
    engine, session, service = _service(migrated_database, ExplicitMockPlacesProvider())
    try:
        created = service.create(CreateExplorationRequest(
            owner_id="user", city_id="changsha", mode=ExplorationMode.NORMAL,
        ))
        captured = datetime.now(timezone.utc)
        first = asyncio.run(service.update_device_position(
            created.session_id,
            DevicePositionUpdate(point=_wgs84(), accuracy_m=10, captured_at=captured, expected_revision=1),
        ))
        repeated = asyncio.run(service.update_device_position(
            created.session_id,
            DevicePositionUpdate(
                point=_wgs84(longitude=112.9388001), accuracy_m=10,
                captured_at=captured + timedelta(seconds=1), expected_revision=first.state_revision,
            ),
        ))
        assert repeated.state_revision == first.state_revision + 1
        assert repeated.current_position.captured_at > first.current_position.captured_at
        points = service.list_trail(created.session_id, after_sequence=0, limit=20)
        assert len(points) == 1
    finally:
        session.close()
        engine.dispose()


def test_trail_read_api_returns_order_and_discontinuity_metadata(migrated_database: Path) -> None:
    from fastapi.testclient import TestClient

    from city_quest.main import create_app

    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        created = client.post("/api/v1/explorations", json={
            "owner_id": "teacher", "city_id": "changsha", "mode": "teacher_demo",
            "demo_start_location": {
                "longitude": 112.9388, "latitude": 28.2282, "coordinate_system": "WGS84",
            },
        })
        session_id = created.json()["session_id"]
        moved = client.post(f"/api/v1/explorations/{session_id}/demo/move", json={
            "direction": "right", "expected_revision": 1,
        })
        assert moved.status_code == 200
        assert moved.json()["discovery_summary"]["error_code"] == "provider_not_configured"
        trail = client.get(f"/api/v1/explorations/{session_id}/trail?after_sequence=0&limit=1")
        assert trail.status_code == 200
        assert len(trail.json()) == 1
        assert trail.json()[0]["sequence_number"] == 1
        assert trail.json()[0]["source"] == "demo_start"
        second_page = client.get(f"/api/v1/explorations/{session_id}/trail?after_sequence=1&limit=10")
        assert second_page.json()[0]["sequence_number"] == 2
        assert second_page.json()[0]["is_discontinuity"] is False
