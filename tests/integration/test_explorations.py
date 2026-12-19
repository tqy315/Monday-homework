"""F1 position state tests using isolated migrated databases."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from city_quest.core.config import Settings
from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.domain.coordinates import CoordinateSystem, GeoPoint
from city_quest.domain.exploration import (
    CreateExplorationRequest,
    DevicePositionUpdate,
    ExplorationMode,
    MoveDirection,
    PositionSource,
    SwitchExplorationModeRequest,
)
from city_quest.main import create_app
from city_quest.services.explorations import ExplorationService


def _settings(database_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{database_path.as_posix()}",
        llm_provider="none",
        demo_move_step_m=10,
    )


def _point(lon=112.9388, lat=28.2282, system="WGS84") -> GeoPoint:
    return GeoPoint(longitude=lon, latitude=lat, coordinate_system=system)


def test_f1_migration_creates_exploration_session_table(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        assert "exploration_sessions" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_normal_mode_accepts_position_and_preserves_source_and_coordinate_system(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        service = ExplorationService(session, _settings(migrated_database))
        created = service.create(CreateExplorationRequest(
            owner_id="student-1", city_id="changsha", mode=ExplorationMode.NORMAL,
        ))
        assert created.status == "awaiting_location"
        captured = datetime.now(timezone.utc) - timedelta(seconds=1)
        updated = service.update_device_position(created.session_id, DevicePositionUpdate(
            point=_point(system="GCJ02"), accuracy_m=8, captured_at=captured,
            expected_revision=created.state_revision,
        ))
        assert updated.status == "active"
        assert updated.current_position is not None
        assert updated.current_position.source == PositionSource.DEVICE_GPS
        assert updated.current_position.is_mock is False
        assert updated.current_position.point.coordinate_system == CoordinateSystem.GCJ02
    finally:
        session.close()
        engine.dispose()


def test_normal_mode_rejects_invalid_coordinates_and_stale_fixes(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        service = ExplorationService(session, _settings(migrated_database))
        created = service.create(CreateExplorationRequest(
            owner_id="student-1", city_id="changsha", mode=ExplorationMode.NORMAL,
        ))
        with pytest.raises(ValidationError):
            DevicePositionUpdate(
                point={"longitude": 181, "latitude": 28.2, "coordinate_system": "WGS84"},
                accuracy_m=5, captured_at=datetime.now(timezone.utc), expected_revision=1,
            )
        current_time = datetime.now(timezone.utc)
        first = service.update_device_position(created.session_id, DevicePositionUpdate(
            point=_point(), accuracy_m=5, captured_at=current_time - timedelta(seconds=2),
            expected_revision=1,
        ))
        with pytest.raises(ApplicationError) as error:
            service.update_device_position(created.session_id, DevicePositionUpdate(
                point=_point(lon=112.939), accuracy_m=5,
                captured_at=current_time - timedelta(seconds=3), expected_revision=first.state_revision,
            ))
        assert error.value.code == ErrorCode.STALE_LOCATION
    finally:
        session.close()
        engine.dispose()


def test_demo_move_pause_resume_reset_and_teleport_are_explicitly_mocked(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        service = ExplorationService(session, _settings(migrated_database))
        created = service.create(CreateExplorationRequest(
            owner_id="teacher-1", city_id="changsha", mode=ExplorationMode.TEACHER_DEMO,
            demo_start_location=_point(),
        ))
        moved = service.move_demo(created.session_id, MoveDirection.NORTH, expected_revision=1)
        assert moved.state_revision == 2
        assert moved.current_position is not None
        assert moved.current_position.source == PositionSource.DEMO_KEYBOARD
        assert moved.current_position.is_mock is True
        assert moved.current_position.point.latitude > created.current_position.point.latitude
        with pytest.raises(ApplicationError) as duplicate_key_event:
            service.move_demo(created.session_id, MoveDirection.NORTH, expected_revision=1)
        assert duplicate_key_event.value.code == ErrorCode.EXPLORATION_CONFLICT

        paused = service.pause_demo(created.session_id, expected_revision=moved.state_revision)
        with pytest.raises(ApplicationError) as error:
            service.move_demo(created.session_id, MoveDirection.EAST, expected_revision=paused.state_revision)
        assert error.value.code == ErrorCode.INVALID_EXPLORATION_STATE

        resumed = service.resume_demo(created.session_id, expected_revision=paused.state_revision)
        teleported = service.teleport_demo(
            created.session_id, _point(lon=112.95), expected_revision=resumed.state_revision,
        )
        assert teleported.current_position.source == PositionSource.DEMO_TELEPORT
        reset = service.reset_demo(created.session_id, expected_revision=teleported.state_revision)
        assert reset.current_position.source == PositionSource.DEMO_RESET
        assert reset.current_position.point == created.demo_start_location
    finally:
        session.close()
        engine.dispose()


def test_mode_switch_never_relabels_demo_coordinates_as_device_gps(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        service = ExplorationService(session, _settings(migrated_database))
        normal = service.create(CreateExplorationRequest(
            owner_id="teacher-1", city_id="changsha", mode=ExplorationMode.NORMAL,
        ))
        demo = service.switch_mode(normal.session_id, SwitchExplorationModeRequest(
            mode=ExplorationMode.TEACHER_DEMO,
            expected_revision=normal.state_revision,
            demo_start_location=_point(system="BD09"),
        ))
        assert demo.current_position.source == PositionSource.DEMO_START
        assert demo.current_position.is_mock is True
        paused = service.pause_demo(demo.session_id, expected_revision=demo.state_revision)
        back_to_normal = service.switch_mode(demo.session_id, SwitchExplorationModeRequest(
            mode=ExplorationMode.NORMAL, expected_revision=paused.state_revision,
        ))
        assert back_to_normal.status == "awaiting_location"
        assert back_to_normal.current_position is None
        with pytest.raises(ApplicationError):
            service.move_demo(demo.session_id, MoveDirection.NORTH, expected_revision=back_to_normal.state_revision)
    finally:
        session.close()
        engine.dispose()


def test_f1_api_exposes_normal_and_demo_controls_with_request_ids(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        normal = client.post("/api/v1/explorations", json={
            "owner_id": "student-1", "city_id": "changsha", "mode": "normal",
        }, headers={"X-Request-ID": "f1-create"})
        assert normal.status_code == 201
        normal_data = normal.json()
        assert normal_data["status"] == "awaiting_location"
        assert normal.headers["X-Request-ID"] == "f1-create"

        updated = client.post(f"/api/v1/explorations/{normal_data['session_id']}/position", json={
            "point": {"longitude": 112.9388, "latitude": 28.2282, "coordinate_system": "WGS84"},
            "accuracy_m": 10, "captured_at": datetime.now(timezone.utc).isoformat(),
            "expected_revision": 1,
        })
        assert updated.status_code == 200
        assert updated.json()["current_position"]["source"] == "device_gps"
        assert updated.json()["current_position"]["is_mock"] is False

        demo = client.post("/api/v1/explorations", json={
            "owner_id": "teacher-1", "city_id": "changsha", "mode": "teacher_demo",
            "demo_start_location": {"longitude": 112.9388, "latitude": 28.2282, "coordinate_system": "GCJ02"},
        })
        assert demo.status_code == 201
        demo_data = demo.json()
        moved = client.post(f"/api/v1/explorations/{demo_data['session_id']}/demo/move", json={
            "direction": "right", "expected_revision": 1,
        })
        assert moved.status_code == 200
        assert moved.json()["current_position"]["source"] == "demo_keyboard"
        assert moved.json()["current_position"]["is_mock"] is True
        arrival = client.post(
            f"/api/v1/explorations/{demo_data['session_id']}/demo/arrival-trigger",
            json={"place_id": "place-1", "expected_revision": moved.json()["state_revision"]},
        )
        assert arrival.status_code == 200
        assert arrival.json()["detected"] is False
        assert arrival.json()["reason"] == "no_itinerary_linked"
