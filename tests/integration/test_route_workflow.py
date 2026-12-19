"""E3 end-to-end itinerary workflow using explicitly marked Mock Providers."""

from __future__ import annotations

import asyncio
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from city_quest.db.models.itinerary import UserConfirmation
from city_quest.db.models.place import PlaceDiscovery, PlaceDiscoveryBatch
from city_quest.domain.coordinates import CoordinateSystem, GeoPoint
from city_quest.domain.discovery import DiscoveryStatus
from city_quest.domain.itinerary import (
    ItineraryConflict,
    ItineraryInvariantError,
    StopStatus,
    VersionProposal,
    VersionStatus,
    SelectionSource,
)
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType
from city_quest.domain.trip_planning import PlannedDayInput
from city_quest.providers.contracts import Coordinates, RouteResponse, RouteStep
from city_quest.services.itineraries import ItineraryService
from city_quest.services.places import PlaceService
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.registry import ToolExecutionError, ToolRegistry
from city_quest.agents.routes import ItinerarySuperAgent


class MarkedMockRoutingProvider:
    """Deterministic test double. Every route declares is_mock=True."""

    name = "explicit_test_mock_routing"
    is_mock = True

    def __init__(self, *, fail: bool = False, duration_s: float | None = None) -> None:
        self.calls = []
        self.fail = fail
        self.duration_s = duration_s

    async def calculate_route(self, request, *, request_id=None, correlation_id=None):
        self.calls.append(request)
        if self.fail:
            raise RuntimeError("Mock route failure")
        distance = round(abs(request.destination.longitude - request.origin.longitude) * 100_000 + 100, 2)
        geometry = [request.origin, request.destination]
        duration_s = self.duration_s if self.duration_s is not None else distance / 1.2
        return RouteResponse(
            origin=request.origin, destination=request.destination, travel_mode="walking",
            distance_m=distance, duration_s=duration_s,
            geometry=geometry, geometry_status="available",
            segments=[RouteStep(
                sequence_number=1, instruction="Mock test route", distance_m=distance,
                duration_s=duration_s, geometry=geometry,
            )],
            provider_name=self.name, route_status="available", is_mock=True,
        )


def _places(session: Session, count: int = 5) -> list[str]:
    service = PlaceService(session)
    result = []
    for index in range(count):
        place = service.upsert(PlaceData(
            name=f"E3 mock place {index}", city_id="changsha",
            category=PlaceCategory.CULTURAL_SITE,
            provider_name="e3_explicit_mock", provider_place_id=f"e3-{uuid4()}",
            source_name="explicit E3 test fixture", source_type=PlaceSourceType.DEMO,
            coordinates=GeoPoint(
                longitude=112.9 + index * 0.001, latitude=28.2,
                coordinate_system=CoordinateSystem.WGS84,
            ),
        ))
        result.append(place.place.id)
    return result


def _workflow(session: Session, provider: MarkedMockRoutingProvider) -> ItinerarySuperAgent:
    return ItinerarySuperAgent(
        session, provider=provider, registry=ToolRegistry(), skill_loader=SkillsLoader(),
    )


def test_initial_selection_creates_ordered_provider_route_segments(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    provider = MarkedMockRoutingProvider()
    try:
        ids = _places(session)
        workflow = _workflow(session, provider)
        itinerary = asyncio.run(workflow.create_initial(
            {"owner_id": "user-1", "city_id": "changsha", "title": "initial",
             "selected_place_ids": ids[:3]},
            actor_id="user-1", request_id="request-1", correlation_id="correlation-1",
        ))
        assert [stop.place_id for stop in itinerary.stops] == ids[:3]
        assert len(itinerary.route_segments) == 2
        assert all(segment.is_mock for segment in itinerary.route_segments)
        assert len(provider.calls) == 2
        assert all(stop.original_user_selection for stop in itinerary.stops)
    finally:
        session.close()
        engine.dispose()


def test_manual_route_auto_schedules_after_measured_walking_time(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    provider = MarkedMockRoutingProvider(duration_s=3661)
    try:
        ids = _places(session, count=2)
        workflow = _workflow(session, provider)
        days = [PlannedDayInput.model_validate({
            "date": date(2027, 8, 1),
            "theme": "自动排程",
            "overview": "根据真实路线安排时间。",
            "stops": [
                {"place_id": ids[0], "arrival_time": "09:00", "visit_duration_min": 60, "notes": ""},
                {"place_id": ids[1], "arrival_time": "09:01", "visit_duration_min": 60, "notes": ""},
            ],
            "notes": "",
        })]
        _, _, daily_plan, _ = asyncio.run(workflow.route_agent.plan_multiday(
            days,
            travel_preference="walking",
            pace="moderate",
            auto_schedule=True,
            request_id="auto-schedule-request",
            correlation_id="auto-schedule-correlation",
            task_id="auto-schedule-task",
        ))
        assert [stop["arrival_time"] for stop in daily_plan[0]["stops"]] == ["09:00", "11:02"]
    finally:
        session.close()
        engine.dispose()


def test_new_user_selected_place_is_protected_and_candidate_waits_for_accept(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    provider = MarkedMockRoutingProvider()
    try:
        ids = _places(session)
        workflow = _workflow(session, provider)
        initial = asyncio.run(workflow.create_initial(
            {"owner_id": "user-1", "city_id": "changsha", "title": "dynamic",
             "selected_place_ids": ids[:2]},
            actor_id="user-1", request_id="request-1", correlation_id="correlation-1",
        ))
        result = asyncio.run(workflow.propose_addition(
            initial.itinerary_id, ids[2], actor_id="user-1", expected_revision=1,
            request_id="request-2", correlation_id="correlation-2",
        ))
        assert result.workflow["status"] == "awaiting_user_confirmation"
        assert result.workflow["is_mock"] is True
        assert result.change.added_place_ids == [ids[2]]
        assert result.current.version_number == 1
        assert result.candidate.status == VersionStatus.CANDIDATE
        assert len(result.candidate.route_segments) == 2

        workflow.accept(
            initial.itinerary_id, actor_id="user-1", expected_revision=result.candidate.state_revision,
        )
        accepted_current = workflow.itineraries.get_current(initial.itinerary_id)
        # The later explicit user choice remains protected in all future proposals.
        with pytest.raises(ItineraryInvariantError, match="User-selected stops"):
            workflow.itineraries.propose(VersionProposal(
                itinerary_id=initial.itinerary_id, expected_revision=accepted_current.state_revision,
                stops=result.current.stops, created_by="test",
            ))
        accepted = accepted_current
        assert accepted.version_number == result.candidate.version_number
        assert ids[2] in [stop.place_id for stop in accepted.stops]
        assert len(accepted.route_segments) == 2
    finally:
        session.close()
        engine.dispose()


def test_discovered_but_unselected_place_cannot_be_added(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        ids = _places(session)
        base = ItineraryService(session).create_trip(
            owner_id="user-1", city_id="changsha", title="discovery",
            selected_place_ids=ids[:2],
        )
        from datetime import datetime, timezone
        timestamp = datetime.now(timezone.utc)
        session.add(PlaceDiscoveryBatch(
            id="batch-e3", exploration_id="explore-e3", center_longitude=112.9,
            center_latitude=28.2, coordinate_system="WGS84", search_radius_m=800,
            provider_name="explicit_mock", position_source="demo", is_mock=True, searched_at=timestamp,
        ))
        session.add(PlaceDiscovery(
            id="discovery-e3", exploration_id="explore-e3", discovery_batch_id="batch-e3",
            place_id=ids[2], discovered_at=timestamp, discovery_longitude=112.9,
            discovery_latitude=28.2, coordinate_system="WGS84", search_radius_m=800,
            discovery_source="explicit_mock", status=DiscoveryStatus.DISCOVERED.value,
        ))
        session.commit()
        workflow = _workflow(session, MarkedMockRoutingProvider())
        with pytest.raises(ItineraryInvariantError, match="explicitly selected"):
            asyncio.run(workflow.propose_addition(
                base.itinerary_id, ids[2], actor_id="user-1", expected_revision=1,
                request_id="request", correlation_id="correlation", exploration_id="explore-e3",
            ))
        assert workflow.itineraries.get_current(base.itinerary_id).version_number == 1
        workflow.itineraries.select_discovered_place("explore-e3", ids[2])
        result = asyncio.run(workflow.propose_addition(
            base.itinerary_id, ids[2], actor_id="user-1", expected_revision=1,
            request_id="request", correlation_id="correlation", exploration_id="explore-e3",
        ))
        selected_stop = next(stop for stop in result.candidate.stops if stop.place_id == ids[2])
        assert selected_stop.selection_source == SelectionSource.DISCOVERY
    finally:
        session.close()
        engine.dispose()


@pytest.mark.parametrize("progress", [StopStatus.COMPLETED, StopStatus.IN_PROGRESS])
def test_route_planner_never_moves_progress_protected_stops(migrated_database, progress) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        ids = _places(session)
        service = ItineraryService(session)
        initial = service.create_trip(
            owner_id="user-1", city_id="changsha", title="protected",
            selected_place_ids=ids[:2],
        )
        if progress == StopStatus.COMPLETED:
            changed = service.mark_stop_completed(initial.itinerary_id, ids[0], expected_revision=1)
        else:
            changed = service.mark_stop_in_progress(initial.itinerary_id, ids[0], expected_revision=1)
        workflow = _workflow(session, MarkedMockRoutingProvider())
        result = asyncio.run(workflow.propose_addition(
            initial.itinerary_id, ids[2], actor_id="user-1", expected_revision=changed.state_revision,
            request_id="request", correlation_id="correlation",
        ))
        assert result.candidate.stops[0].place_id == ids[0]
        assert result.candidate.stops[0].status == progress
    finally:
        session.close()
        engine.dispose()


def test_route_addition_restarts_after_last_visited_stop(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    provider = MarkedMockRoutingProvider()
    try:
        ids = _places(session, count=4)
        service = ItineraryService(session)
        workflow = _workflow(session, provider)
        initial = asyncio.run(workflow.create_initial(
            {"owner_id": "user-1", "city_id": "changsha", "title": "visited anchor",
             "selected_place_ids": ids[:3]},
            actor_id="user-1", request_id="request", correlation_id="correlation",
        ))
        completed_first = service.mark_stop_completed(
            initial.itinerary_id, ids[0], expected_revision=initial.state_revision,
        )
        completed_second = service.mark_stop_completed(
            initial.itinerary_id, ids[1], expected_revision=completed_first.state_revision,
        )
        result = asyncio.run(workflow.propose_addition(
            completed_second.itinerary_id, ids[3], actor_id="user-1",
            expected_revision=completed_second.state_revision,
            request_id="request", correlation_id="correlation",
        ))
        assert [stop.place_id for stop in result.candidate.stops] == [ids[0], ids[1], ids[3], ids[2]]
        assert result.candidate.stops[0].status == StopStatus.COMPLETED
        assert result.candidate.stops[1].status == StopStatus.COMPLETED
        assert len(provider.calls) == 4
        assert provider.calls[-2].origin.longitude == pytest.approx(112.901)
        assert provider.calls[-2].destination.longitude == pytest.approx(112.903)
    finally:
        session.close()
        engine.dispose()


def test_route_planner_keeps_locked_stops_at_their_exact_position(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        ids = _places(session)
        service = ItineraryService(session)
        initial = service.create_trip(
            owner_id="user-1", city_id="changsha", title="locked",
            selected_place_ids=ids[:2],
        )
        locked = service.set_stop_locked(initial.itinerary_id, ids[1], locked=True, expected_revision=1)
        result = asyncio.run(_workflow(session, MarkedMockRoutingProvider()).propose_addition(
            initial.itinerary_id, ids[2], actor_id="user-1", expected_revision=locked.state_revision,
            request_id="request", correlation_id="correlation",
        ))
        locked_stop = next(stop for stop in result.candidate.stops if stop.place_id == ids[1])
        assert result.candidate.stops.index(locked_stop) == 1
        assert locked_stop.is_locked
    finally:
        session.close()
        engine.dispose()


def test_route_provider_failure_leaves_active_version_unchanged(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        ids = _places(session)
        base = ItineraryService(session).create_trip(
            owner_id="user-1", city_id="changsha", title="failure",
            selected_place_ids=ids[:2],
        )
        workflow = _workflow(session, MarkedMockRoutingProvider(fail=True))
        with pytest.raises(ToolExecutionError, match="Tool execution failed"):
            asyncio.run(workflow.propose_addition(
                base.itinerary_id, ids[2], actor_id="user-1", expected_revision=1,
                request_id="request", correlation_id="correlation",
            ))
        assert workflow.itineraries.get_current(base.itinerary_id).version_number == 1
        assert workflow.itineraries.repository.candidate(base.itinerary_id) is None
    finally:
        session.close()
        engine.dispose()


def test_reject_undo_and_concurrent_revision_keep_version_history(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    try:
        ids = _places(session)
        workflow = _workflow(session, MarkedMockRoutingProvider())
        initial = asyncio.run(workflow.create_initial(
            {"owner_id": "user-1", "city_id": "changsha", "title": "history",
             "selected_place_ids": ids[:2]},
            actor_id="user-1", request_id="request", correlation_id="correlation",
        ))
        proposal = asyncio.run(workflow.propose_addition(
            initial.itinerary_id, ids[2], actor_id="user-1", expected_revision=1,
            request_id="request", correlation_id="correlation",
        ))
        rejected = workflow.reject(
            initial.itinerary_id, actor_id="user-1", expected_revision=proposal.candidate.state_revision,
        )
        assert rejected.version_number == 1
        assert len(rejected.route_segments) == 1
        assert workflow.itineraries.repository.version(initial.itinerary_id, proposal.candidate.version_number).status == "rejected"

        second = asyncio.run(workflow.propose_addition(
            initial.itinerary_id, ids[3], actor_id="user-1", expected_revision=rejected.state_revision,
            request_id="request", correlation_id="correlation",
        ))
        accepted = workflow.accept(
            initial.itinerary_id, actor_id="user-1", expected_revision=second.candidate.state_revision,
        )
        with pytest.raises(ItineraryConflict, match="concurrently"):
            workflow.undo(initial.itinerary_id, actor_id="user-1", expected_revision=accepted.state_revision - 1)
        undone = workflow.undo(initial.itinerary_id, actor_id="user-1", expected_revision=accepted.state_revision)
        assert undone.version_number > accepted.version_number
        assert undone.status == VersionStatus.ACTIVE
        assert len(undone.route_segments) == 1
        actions = list(session.scalars(select(UserConfirmation.action).where(
            UserConfirmation.itinerary_id == initial.itinerary_id,
        )))
        assert "rejected" in actions and "accepted" in actions and "undone" in actions
        assert len(workflow.itineraries.get_history(initial.itinerary_id)) == 4
    finally:
        session.close()
        engine.dispose()


def test_route_tool_registry_records_provider_call_with_mock_provenance(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    provider = MarkedMockRoutingProvider()
    try:
        ids = _places(session)
        workflow = _workflow(session, provider)
        initial = asyncio.run(workflow.create_initial(
            {"owner_id": "user-1", "city_id": "changsha", "title": "tool", "selected_place_ids": ids[:2]},
            actor_id="user-1", request_id="request", correlation_id="correlation",
        ))
        assert workflow.registry.get("calculate_walking_route") is not None
        tool_records = [record for record in workflow.registry.execution_records if record.name == "calculate_walking_route"]
        assert len(tool_records) == 1
        assert tool_records[0].status == "succeeded"
        assert tool_records[0].is_mock is True
        assert initial.route_segments[0].is_mock is True
    finally:
        session.close()
        engine.dispose()
