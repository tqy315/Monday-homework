"""E1 itinerary state, immutable snapshots, user confirmation, and conflict rules."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from city_quest.db.models.itinerary import ItineraryVersion, UserConfirmation
from city_quest.db.models.place import (
    PlaceDiscovery,
    PlaceDiscoveryBatch,
)
from city_quest.domain.discovery import DiscoveryStatus
from city_quest.domain.itinerary import (
    ConfirmationAction,
    ItineraryConflict,
    ItineraryInvariantError,
    ItineraryStatus,
    SelectionSource,
    StopSpec,
    StopStatus,
    TripStatus,
    VersionProposal,
    VersionStatus,
)
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType
from city_quest.services.itineraries import ItineraryService
from city_quest.services.places import PlaceService


def _create_places(session: Session, count: int = 4) -> list[str]:
    service = PlaceService(session)
    ids = []
    for number in range(count):
        result = service.upsert(PlaceData(
            name=f"E1 测试地点 {number}",
            city_id="changsha",
            category=PlaceCategory.CULTURAL_SITE,
            address=f"测试路 {number} 号",
            provider_name="e1_test",
            provider_place_id=f"e1-{number}",
            source_name="explicit test fixture",
            source_type=PlaceSourceType.DEMO,
        ))
        ids.append(result.place.id)
    return ids


def _service(migrated_database):
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    session = Session(engine, expire_on_commit=False)
    return engine, session, ItineraryService(session)


def _initial(service: ItineraryService, ids: list[str]):
    return service.create_trip(
        owner_id="user-1",
        city_id="changsha",
        title="用户选择的长沙行程",
        selected_place_ids=ids[:2],
    )


def test_migration_creates_domain_tables_and_constraints(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        inspector = inspect(engine)
        assert {
            "trips", "itineraries", "itinerary_versions", "itinerary_stops",
            "route_segments", "itinerary_user_confirmations",
        }.issubset(inspector.get_table_names())
        indexes = {item["name"]: item for item in inspector.get_indexes("itinerary_versions")}
        assert indexes["uq_itinerary_one_active_version"]["unique"]
        assert indexes["uq_itinerary_one_candidate_version"]["unique"]
        assert any(item["name"] == "uq_itinerary_stop_sequence" for item in inspector.get_unique_constraints("itinerary_stops"))
    finally:
        engine.dispose()


def test_initial_plan_requires_real_user_selected_places_and_creates_active_version(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        with pytest.raises(ItineraryInvariantError, match="at least one"):
            _initial(service, [])
        snapshot = _initial(service, ids)
        assert snapshot.version_number == 1
        assert snapshot.status == VersionStatus.ACTIVE
        assert [stop.place_id for stop in snapshot.stops] == ids[:2]
        assert [stop.place_name for stop in snapshot.stops] == [
            "E1 测试地点 0",
            "E1 测试地点 1",
        ]
        assert all(stop.original_user_selection for stop in snapshot.stops)
        assert all(stop.selection_source == SelectionSource.USER for stop in snapshot.stops)
    finally:
        session.close()
        engine.dispose()


def test_legacy_budget_data_is_kept_in_storage_but_hidden_from_itinerary_api_snapshot(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        active = _initial(service, ids)
        version = session.get(ItineraryVersion, active.version_id)
        version.planning_request = {
            "destination": "changsha",
            "budget_amount": "500",
            "currency": "CNY",
            "budget_level": "moderate",
        }
        legacy_summary = {"budget_used": "420.00", "currency": "CNY"}
        version.legacy_budget_summary = legacy_summary
        session.commit()

        snapshot = service.get_current(active.itinerary_id)

        assert snapshot.planning_request == {"destination": "changsha"}
        assert not hasattr(snapshot, "budget_summary")
        assert version.legacy_budget_summary == legacy_summary
    finally:
        session.close()
        engine.dispose()


def test_discovered_place_must_be_explicitly_selected_before_itinerary_entry(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        batch = PlaceDiscoveryBatch(
            id="batch-1", exploration_id="explore-1", center_longitude=112.9,
            center_latitude=28.2, coordinate_system="WGS84", search_radius_m=800,
            provider_name="demo", position_source="demo", is_mock=True,
            searched_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        )
        session.add(batch)
        session.add(PlaceDiscovery(
            id="discovery-1", exploration_id="explore-1", discovery_batch_id=batch.id,
            place_id=ids[2], discovered_at=batch.searched_at,
            discovery_longitude=112.9, discovery_latitude=28.2,
            coordinate_system="WGS84", search_radius_m=800,
            discovery_source="demo", status=DiscoveryStatus.DISCOVERED.value,
        ))
        session.commit()

        with pytest.raises(ItineraryInvariantError, match="explicitly selected"):
            _initial(service, ids[2:3])
        service.select_discovered_place("explore-1", ids[2])
        snapshot = _initial(service, ids[2:3])
        assert snapshot.stops[0].place_id == ids[2]
        assert snapshot.stops[0].original_user_selection
    finally:
        session.close()
        engine.dispose()


def test_candidate_is_immutable_and_preserves_completed_locked_and_original_stops(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        initial = _initial(service, ids)
        locked = service.set_stop_locked(initial.itinerary_id, ids[1], locked=True, expected_revision=1)
        completed = service.mark_stop_completed(locked.itinerary_id, ids[0], expected_revision=2)
        service.record_user_selection(initial.itinerary_id, ids[2], actor_id="user-1")
        service.record_user_selection(initial.itinerary_id, ids[3], actor_id="user-1")
        # Allowed change: add a newly user-selected stop while retaining protected positions.
        candidate = service.propose(VersionProposal(
            itinerary_id=completed.itinerary_id,
            expected_revision=3,
            stops=[
                StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True),
                StopSpec(place_id=ids[1], is_locked=True, original_user_selection=True),
                StopSpec(place_id=ids[2]),
            ],
            created_by="route_agent",
            change_reason="Add user-selected stop",
        ))
        active = service.get_current(initial.itinerary_id)
        assert candidate.status == VersionStatus.CANDIDATE
        assert active.version_number == completed.version_number
        assert [stop.place_id for stop in active.stops] == ids[:2]

        invalid_plans = [
            [StopSpec(place_id=ids[1], is_locked=True, original_user_selection=True),
             StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True),
             StopSpec(place_id=ids[2])],
            [StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True),
             StopSpec(place_id=ids[2])],
            [StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True),
             StopSpec(place_id=ids[1], original_user_selection=True),
             StopSpec(place_id=ids[2])],
            [StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True),
             StopSpec(place_id=ids[2], original_user_selection=True),
             StopSpec(place_id=ids[1], is_locked=True, original_user_selection=True)],
        ]
        # Reject the already-open candidate so each independent invalid proposal can be checked.
        service.reject(initial.itinerary_id, actor_id="user-1", expected_revision=4)
        for plan_number, plan in enumerate(invalid_plans, start=1):
            try:
                service.propose(VersionProposal(
                    itinerary_id=initial.itinerary_id,
                    expected_revision=5,
                    stops=plan,
                    created_by="route_agent",
                ))
            except ItineraryInvariantError:
                continue
            raise AssertionError(f"invalid candidate plan {plan_number} must be rejected")
        assert service.get_current(initial.itinerary_id).version_number == completed.version_number
    finally:
        session.close()
        engine.dispose()


def test_accept_reject_undo_and_confirmation_audit(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        current = _initial(service, ids)
        service.record_user_selection(current.itinerary_id, ids[2], actor_id="user-1")
        candidate = service.propose(VersionProposal(
            itinerary_id=current.itinerary_id,
            expected_revision=1,
            stops=[
                StopSpec(place_id=ids[0], original_user_selection=True),
                StopSpec(place_id=ids[1], original_user_selection=True),
                StopSpec(place_id=ids[2]),
            ],
            created_by="route_agent",
        ))
        accepted = service.accept(candidate.itinerary_id, actor_id="user-1", expected_revision=candidate.state_revision)
        assert accepted.version_number == candidate.version_number
        assert accepted.state_revision == 3
        assert accepted.status == VersionStatus.ACTIVE
        history = service.get_history(accepted.itinerary_id)
        assert history[0].status == VersionStatus.SUPERSEDED
        assert history[1].status == VersionStatus.ACTIVE

        restored = service.undo(accepted.itinerary_id, actor_id="user-1", expected_revision=3)
        assert restored.version_number == 3
        assert restored.state_revision == 4
        assert [stop.place_id for stop in restored.stops] == ids[:2]
        assert restored.based_on_version_number == 2

        service.record_user_selection(restored.itinerary_id, ids[3], actor_id="user-1")
        rejected_candidate = service.propose(VersionProposal(
            itinerary_id=restored.itinerary_id,
            expected_revision=4,
            stops=[
                StopSpec(place_id=ids[0], original_user_selection=True),
                StopSpec(place_id=ids[1], original_user_selection=True),
                StopSpec(place_id=ids[3]),
            ],
            created_by="route_agent",
        ))
        before_reject = service.get_current(restored.itinerary_id)
        after_reject = service.reject(restored.itinerary_id, actor_id="user-1", expected_revision=5, note="Keep current plan")
        assert after_reject.version_number == before_reject.version_number
        assert [stop.place_id for stop in after_reject.stops] == [stop.place_id for stop in before_reject.stops]
        assert service.repository.version(restored.itinerary_id, rejected_candidate.version_number).status == "rejected"
        actions = [item.action for item in service.repository.confirmations(restored.itinerary_id)]
        assert actions == ["accepted", "undone", "rejected"]
    finally:
        session.close()
        engine.dispose()


def test_stale_revision_conflicts_and_replanning_failure_preserves_current(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        current = _initial(service, ids)
        service.record_user_selection(current.itinerary_id, ids[2], actor_id="user-1")
        proposal = VersionProposal(
            itinerary_id=current.itinerary_id,
            expected_revision=1,
            stops=[
                StopSpec(place_id=ids[0], original_user_selection=True),
                StopSpec(place_id=ids[1], original_user_selection=True),
                StopSpec(place_id=ids[2]),
            ],
            created_by="route_agent",
        )
        # Invalid planning fails before creating a version and leaves active state intact.
        invalid = proposal.model_copy(update={"stops": [StopSpec(place_id=ids[2], original_user_selection=True)]})
        with pytest.raises(ItineraryInvariantError):
            service.propose(invalid)
        assert service.get_current(current.itinerary_id).version_number == 1
        candidate = service.propose(proposal)
        with pytest.raises(ItineraryConflict, match="concurrently"):
            service.accept(candidate.itinerary_id, actor_id="user-1", expected_revision=1)
        assert service.get_current(current.itinerary_id).version_number == 1
        assert service.repository.candidate(current.itinerary_id) is not None
    finally:
        session.close()
        engine.dispose()


def test_two_sessions_cannot_commit_candidates_from_a_stale_revision(migrated_database) -> None:
    engine_one, first_session, first_service = _service(migrated_database)
    engine_two = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    second_session = Session(engine_two, expire_on_commit=False)
    second_service = ItineraryService(second_session)
    try:
        ids = _create_places(first_session)
        initial = _initial(first_service, ids)
        first_service.record_user_selection(initial.itinerary_id, ids[2], actor_id="user-1")
        # Session one reads the current aggregate version before session two commits.
        stale = first_service.get_current(initial.itinerary_id)
        second_service.set_stop_locked(initial.itinerary_id, ids[1], locked=True, expected_revision=1)

        with pytest.raises(ItineraryConflict, match="concurrently"):
            first_service.propose(VersionProposal(
                itinerary_id=stale.itinerary_id,
                expected_revision=stale.state_revision,
                stops=[
                    StopSpec(place_id=ids[0], original_user_selection=True),
                    StopSpec(place_id=ids[1], original_user_selection=True),
                    StopSpec(place_id=ids[2]),
                ],
                created_by="route_agent",
            ))
        latest = ItineraryService(second_session).get_current(initial.itinerary_id)
        assert latest.version_number == 2
        assert latest.state_revision == 2
        assert len(first_service.get_history(initial.itinerary_id)) == 2
    finally:
        first_session.close()
        second_session.close()
        engine_one.dispose()
        engine_two.dispose()


def test_undo_cannot_revert_completed_or_locked_stop_protection(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        initial = _initial(service, ids)
        completed = service.mark_stop_completed(initial.itinerary_id, ids[0], expected_revision=1)
        with pytest.raises(ItineraryInvariantError, match="Completed stops"):
            service.undo(initial.itinerary_id, actor_id="user-1", expected_revision=completed.state_revision)

        next_initial = _initial(service, ids[2:4])
        locked = service.set_stop_locked(next_initial.itinerary_id, ids[3], locked=True, expected_revision=1)
        with pytest.raises(ItineraryInvariantError, match="Locked stops"):
            service.undo(next_initial.itinerary_id, actor_id="user-1", expected_revision=locked.state_revision)
    finally:
        session.close()
        engine.dispose()


def test_itinerary_and_trip_state_machines_reject_invalid_transitions(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        initial = _initial(service, ids)
        paused = service.transition_itinerary(initial.itinerary_id, ItineraryStatus.PAUSED, expected_revision=1)
        assert paused.itinerary_status == ItineraryStatus.PAUSED
        active = service.transition_itinerary(initial.itinerary_id, ItineraryStatus.ACTIVE, expected_revision=2)
        assert active.itinerary_status == ItineraryStatus.ACTIVE
        with pytest.raises(ItineraryInvariantError, match="cannot transition"):
            service.transition_itinerary(initial.itinerary_id, ItineraryStatus.ACTIVE, expected_revision=3)

        trip = service.repository.trip(initial.trip_id)
        assert trip is not None and trip.status == "active"
        completed = service.transition_trip(initial.trip_id, TripStatus.COMPLETED)
        assert completed.status == "completed"
        with pytest.raises(ItineraryInvariantError, match="cannot transition"):
            service.transition_trip(initial.trip_id, TripStatus.ACTIVE)
    finally:
        session.close()
        engine.dispose()


def test_stop_progress_transitions_and_pending_candidate_isolation(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        initial = _initial(service, ids)
        in_progress = service.mark_stop_in_progress(initial.itinerary_id, ids[0], expected_revision=1)
        assert in_progress.stops[0].status == StopStatus.IN_PROGRESS
        with pytest.raises(ItineraryInvariantError, match="Only one"):
            service.mark_stop_in_progress(initial.itinerary_id, ids[1], expected_revision=2)
        completed = service.mark_stop_completed(initial.itinerary_id, ids[0], expected_revision=2)
        assert completed.stops[0].status == StopStatus.COMPLETED
        assert completed.stops[0].completed_at is not None

        skipped = service.skip_stop(initial.itinerary_id, ids[1], expected_revision=3)
        assert skipped.stops[1].status == StopStatus.SKIPPED
        with pytest.raises(ItineraryInvariantError, match="Only planned"):
            service.skip_stop(initial.itinerary_id, ids[1], expected_revision=4)

        service.record_user_selection(initial.itinerary_id, ids[2], actor_id="user-1")
        candidate = service.propose(VersionProposal(
            itinerary_id=initial.itinerary_id,
            expected_revision=4,
            stops=[
                StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True,
                         completed_at=completed.stops[0].completed_at),
                StopSpec(place_id=ids[1], status=StopStatus.SKIPPED, original_user_selection=True),
                StopSpec(place_id=ids[2]),
            ],
            created_by="route_agent",
        ))
        with pytest.raises(ItineraryConflict, match="pending candidate"):
            service.set_stop_locked(initial.itinerary_id, ids[1], locked=True, expected_revision=candidate.state_revision)
    finally:
        session.close()
        engine.dispose()


def test_progress_transitions_preserve_candidate_lock_isolation(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        initial = _initial(service, ids)
        in_progress = service.mark_stop_in_progress(initial.itinerary_id, ids[0], expected_revision=1)
        assert in_progress.stops[0].status == StopStatus.IN_PROGRESS
        with pytest.raises(ItineraryInvariantError, match="Only one"):
            service.mark_stop_in_progress(initial.itinerary_id, ids[1], expected_revision=2)
        completed = service.mark_stop_completed(initial.itinerary_id, ids[0], expected_revision=2)
        assert completed.stops[0].status == StopStatus.COMPLETED
        assert completed.stops[0].completed_at is not None

        skipped = service.skip_stop(initial.itinerary_id, ids[1], expected_revision=3)
        assert skipped.stops[1].status == StopStatus.SKIPPED
        with pytest.raises(ItineraryInvariantError, match="Only planned"):
            service.skip_stop(initial.itinerary_id, ids[1], expected_revision=4)

        service.record_user_selection(initial.itinerary_id, ids[2], actor_id="user-1")
        candidate = service.propose(VersionProposal(
            itinerary_id=initial.itinerary_id,
            expected_revision=4,
            stops=[
                StopSpec(place_id=ids[0], status=StopStatus.COMPLETED, original_user_selection=True,
                         completed_at=completed.stops[0].completed_at),
                StopSpec(place_id=ids[1], status=StopStatus.SKIPPED, original_user_selection=True),
                StopSpec(place_id=ids[2]),
            ],
            created_by="route_agent",
        ))
        with pytest.raises(ItineraryConflict, match="pending candidate"):
            service.set_stop_locked(initial.itinerary_id, ids[1], locked=True, expected_revision=candidate.state_revision)
    finally:
        session.close()
        engine.dispose()


def test_database_rejects_two_candidates_for_one_itinerary(migrated_database) -> None:
    engine, session, service = _service(migrated_database)
    try:
        ids = _create_places(session)
        current = _initial(service, ids)
        service.record_user_selection(current.itinerary_id, ids[2], actor_id="user-1")
        service.propose(VersionProposal(
            itinerary_id=current.itinerary_id,
            expected_revision=1,
            stops=[StopSpec(place_id=ids[0], original_user_selection=True),
                    StopSpec(place_id=ids[1], original_user_selection=True),
                    StopSpec(place_id=ids[2])],
            created_by="route_agent",
        ))
        duplicate = ItineraryVersion(
            id="duplicate-candidate", itinerary_id=current.itinerary_id,
            version_number=3, based_on_version_number=1, status="candidate",
            created_by="test", change_reason="database invariant test",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
    finally:
        session.close()
        engine.dispose()
