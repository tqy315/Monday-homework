"""Transactional itinerary state machine and optimistic version management."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from city_quest.db.models.itinerary import (
    Itinerary,
    ItineraryStop,
    ItineraryVersion,
    Trip,
    UserConfirmation,
    UserPlaceSelection,
)
from city_quest.db.models.place import Place, PlaceDiscovery
from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.discovery import DiscoveryStatus
from city_quest.domain.itinerary import (
    ConfirmationAction,
    ItineraryConflict,
    ItineraryChangeReason,
    ItineraryInvariantError,
    ItinerarySnapshot,
    ItineraryStopSnapshot,
    ItineraryStatus,
    SelectionSource,
    StopSpec,
    StopStatus,
    TripStatus,
    VersionProposal,
    VersionStatus,
    RouteSegmentSnapshot,
    RouteSegmentSpec,
)
from city_quest.repositories.itineraries import ItineraryRepository


class ItineraryService:
    """Own user selection, stop protection, immutable proposals, and confirmation."""

    def __init__(self, session: Session, *, now_fn=None) -> None:
        self.session = session
        self.repository = ItineraryRepository(session)
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    def validate_exploration_link(self, itinerary_id: str, *, owner_id: str, city_id: str) -> None:
        """Require an exploration to link only to its owner's active city itinerary."""
        if self.repository.owned_active_itinerary(
            itinerary_id, owner_id=owner_id, city_id=city_id,
        ) is None:
            raise ItineraryInvariantError(
                "Exploration itinerary must be active and belong to the same owner and city.",
            )

    def create_trip(
        self,
        *,
        owner_id: str,
        city_id: str,
        title: str,
        selected_place_ids: list[str],
        travel_mode: str = "walking",
        time_budget_min: int | None = None,
        start_location: GeoPoint | None = None,
        route_segments: list[RouteSegmentSpec] | None = None,
    ) -> ItinerarySnapshot:
        """Create an initial active itinerary from explicit user selection only."""
        if travel_mode not in {"walking", "cycling", "driving", "transit"}:
            raise ItineraryInvariantError("Unsupported itinerary travel mode")
        if time_budget_min is not None and time_budget_min < 1:
            raise ItineraryInvariantError("Time budget must be a positive number of minutes")
        if not selected_place_ids:
            raise ItineraryInvariantError("An initial itinerary requires at least one user-selected place")
        if len(selected_place_ids) != len(set(selected_place_ids)):
            raise ItineraryInvariantError("A place cannot occur twice in one itinerary version")
        self._require_places(selected_place_ids)
        self._require_no_unselected_discoveries(selected_place_ids)
        trip = Trip(
            id=str(uuid4()), owner_id=owner_id, city_id=city_id, title=title,
            status=TripStatus.ACTIVE.value,
        )
        itinerary = Itinerary(
            id=str(uuid4()), trip_id=trip.id, current_version_number=1,
            state_revision=1, status=ItineraryStatus.ACTIVE.value,
        )
        version = ItineraryVersion(
            id=str(uuid4()), itinerary_id=itinerary.id, version_number=1,
            based_on_version_number=None, status=VersionStatus.ACTIVE.value,
            created_by="user", change_reason="Initial user-selected itinerary",
            travel_mode=travel_mode,
            time_budget_min=time_budget_min,
            start_location=start_location.model_dump(mode="json") if start_location else None,
            created_reason=ItineraryChangeReason.INITIAL_PLAN.value,
        )
        self.session.add(trip)
        self.session.flush()
        self.session.add(itinerary)
        self.session.flush()
        self.session.add(version)
        self.session.flush()
        specs = [StopSpec(
            place_id=place_id,
            original_user_selection=True,
            selection_source=SelectionSource.USER,
        ) for place_id in selected_place_ids]
        self._add_stops(version.id, specs)
        if route_segments:
            self._add_route_segments(version.id, route_segments, specs)
        self._record_user_selections(itinerary.id, selected_place_ids, owner_id)
        self.session.commit()
        return self.get_current(itinerary.id)

    def create_ai_trip_candidate(
        self,
        *,
        owner_id: str,
        city_id: str,
        title: str,
        stops: list[StopSpec],
        route_segments: list[RouteSegmentSpec],
        travel_mode: str,
        planning_request: dict,
        daily_plan: list[dict],
    ) -> tuple[ItinerarySnapshot, ItinerarySnapshot]:
        """Create an empty active baseline and a user-confirmed AI candidate."""
        place_ids = [stop.place_id for stop in stops]
        if not place_ids or len(place_ids) != len(set(place_ids)):
            raise ItineraryInvariantError("AI planning must return distinct, provider-backed places")
        if not daily_plan:
            raise ItineraryInvariantError("AI planning must return at least one dated day")
        if travel_mode not in {"walking", "transit", "driving", "mixed"}:
            raise ItineraryInvariantError("Unsupported itinerary travel preference")
        self._require_places(place_ids)

        trip = Trip(
            id=str(uuid4()), owner_id=owner_id, city_id=city_id, title=title,
            status=TripStatus.ACTIVE.value,
        )
        itinerary = Itinerary(
            id=str(uuid4()), trip_id=trip.id, current_version_number=1,
            state_revision=1, status=ItineraryStatus.ACTIVE.value,
        )
        baseline = ItineraryVersion(
            id=str(uuid4()), itinerary_id=itinerary.id, version_number=1,
            based_on_version_number=None, status=VersionStatus.ACTIVE.value,
            created_by="system", change_reason="AI trip planning baseline",
            travel_mode=travel_mode,
            created_reason=ItineraryChangeReason.INITIAL_PLAN.value,
        )
        self.session.add(trip)
        self.session.flush()
        self.session.add(itinerary)
        self.session.flush()
        self.session.add(baseline)
        self.session.flush()

        candidate = ItineraryVersion(
            id=str(uuid4()), itinerary_id=itinerary.id, version_number=2,
            based_on_version_number=1, status=VersionStatus.CANDIDATE.value,
            created_by="super_agent", change_reason="Initial AI travel plan awaiting confirmation",
            travel_mode=travel_mode,
            created_reason=ItineraryChangeReason.INITIAL_PLAN.value,
            planning_request=planning_request,
            daily_plan=daily_plan,
        )
        self.session.add(candidate)
        self.session.flush()
        self._add_stops(candidate.id, stops)
        self._add_route_segments(candidate.id, route_segments, stops)
        self._advance_revision(itinerary.id, 1, 1, 2, self.now_fn())
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise ItineraryConflict("Concurrent trip planning changed the itinerary") from error
        return self.get_current(itinerary.id), self._snapshot(itinerary, candidate)

    def get_current(self, itinerary_id: str) -> ItinerarySnapshot:
        itinerary = self._require_itinerary(itinerary_id)
        return self._snapshot(itinerary, self.repository.current_version(itinerary))

    def get_history(self, itinerary_id: str) -> list[ItinerarySnapshot]:
        itinerary = self._require_itinerary(itinerary_id)
        return [self._snapshot(itinerary, version) for version in self.repository.history(itinerary_id)]

    def propose(self, proposal: VersionProposal) -> ItinerarySnapshot:
        """Validate a full candidate snapshot while leaving the current version active."""
        itinerary = self.validate_proposal(proposal)
        current = self.repository.current_version(itinerary)
        pending_candidate = self.repository.candidate(itinerary.id)
        if pending_candidate is not None:
            pending_candidate.status = VersionStatus.REJECTED.value
            self.session.flush()
        candidate_specs = list(proposal.stops)
        version = ItineraryVersion(
            id=str(uuid4()), itinerary_id=itinerary.id,
            version_number=max(item.version_number for item in self.repository.history(itinerary.id)) + 1,
            based_on_version_number=current.version_number,
            status=VersionStatus.CANDIDATE.value,
            created_by=proposal.created_by,
            change_reason=proposal.change_reason,
            travel_mode=proposal.travel_mode,
            time_budget_min=proposal.time_budget_min,
            start_location=proposal.start_location.model_dump(mode="json") if proposal.start_location else None,
            created_reason=proposal.created_reason.value,
            planning_request=proposal.planning_request,
            daily_plan=proposal.daily_plan,
        )
        self.session.add(version)
        self.session.flush()
        self._add_stops(version.id, candidate_specs)
        self._add_route_segments(version.id, proposal.route_segments, candidate_specs)
        if pending_candidate is not None:
            resulting_revision = proposal.expected_revision + 1
            self.session.add(UserConfirmation(
                id=str(uuid4()), itinerary_id=itinerary.id, version_id=pending_candidate.id,
                action=ConfirmationAction.REJECTED.value,
                actor_id=proposal.actor_id or proposal.created_by,
                expected_revision=proposal.expected_revision,
                resulting_revision=resulting_revision,
                note=(
                    f"Superseded by an explicit revision based on version "
                    f"{proposal.source_version_number}."
                ),
            ))
        self._advance_revision(
            itinerary.id,
            proposal.expected_revision,
            itinerary.current_version_number,
            proposal.expected_revision + 1,
            self.now_fn(),
        )
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise ItineraryConflict("A concurrent change created another pending candidate") from error
        return self._snapshot(itinerary, version)

    def validate_proposal(self, proposal: VersionProposal) -> Itinerary:
        """Run deterministic E1 checks without writing a candidate version."""
        itinerary = self._require_itinerary(proposal.itinerary_id)
        self._check_revision(itinerary, proposal.expected_revision)
        if itinerary.status != ItineraryStatus.ACTIVE.value:
            raise ItineraryInvariantError("Only an active itinerary can receive a new proposal")
        current = self.repository.current_version(itinerary)
        pending_candidate = self.repository.candidate(itinerary.id)
        source_version = pending_candidate or current
        if proposal.source_version_number is not None and proposal.source_version_number != source_version.version_number:
            raise ItineraryConflict("The selected edit base version is no longer available. Reload the itinerary.")
        if pending_candidate is not None and proposal.source_version_number != pending_candidate.version_number:
            raise ItineraryConflict("A candidate is awaiting confirmation. Choose that candidate as the edit base or resolve it first.")
        current_stops = self.repository.stops(current.id)
        source_stops = self.repository.stops(source_version.id)
        candidate_specs = list(proposal.stops)
        explicit_removals = set(proposal.user_removed_place_ids)
        self._validate_candidate(current_stops, candidate_specs, explicit_removals=explicit_removals)
        if pending_candidate is not None:
            self._validate_candidate(source_stops, candidate_specs, explicit_removals=explicit_removals)
        self._require_places([item.place_id for item in candidate_specs])
        self._require_user_selections(itinerary.id, [item.place_id for item in candidate_specs])
        self._require_selected_discoveries(itinerary.id, candidate_specs)
        if proposal.route_segments:
            if proposal.daily_plan:
                expected_pairs = [
                    (left["place_id"], right["place_id"])
                    for day in proposal.daily_plan
                    for left, right in zip(day.get("stops", []), day.get("stops", [])[1:])
                ]
            else:
                expected_pairs = list(zip(
                    [item.place_id for item in candidate_specs],
                    [item.place_id for item in candidate_specs][1:],
                ))
            actual_pairs = [(item.from_place_id, item.to_place_id) for item in proposal.route_segments]
            if actual_pairs != expected_pairs:
                raise ItineraryInvariantError("Provider routes must cover each adjacent stop pair in order")
        return itinerary

    def select_discovered_place(self, exploration_id: str, place_id: str) -> None:
        """Record explicit user selection before a discovered Place can enter a plan."""
        discovery = self.session.scalar(select(PlaceDiscovery).where(
            PlaceDiscovery.exploration_id == exploration_id,
            PlaceDiscovery.place_id == place_id,
        ))
        if discovery is None:
            raise ItineraryInvariantError("Place has not been discovered in this exploration")
        discovery.status = DiscoveryStatus.SELECTED.value
        discovery.updated_at = self.now_fn()
        self.session.commit()

    def record_user_selection(
        self,
        itinerary_id: str,
        place_id: str,
        *,
        actor_id: str,
        exploration_id: str | None = None,
    ) -> UserPlaceSelection:
        """Persist the explicit user action that authorizes a new itinerary stop."""
        self._require_itinerary(itinerary_id)
        self._require_places([place_id])
        discoveries = list(self.session.scalars(select(PlaceDiscovery).where(
            PlaceDiscovery.place_id == place_id,
        )))
        if discoveries:
            discovery = self.session.scalar(select(PlaceDiscovery).where(
                PlaceDiscovery.exploration_id == exploration_id,
                PlaceDiscovery.place_id == place_id,
            ))
            if not exploration_id or discovery is None or discovery.status != DiscoveryStatus.SELECTED.value:
                raise ItineraryInvariantError("Discovery must be explicitly selected before recording itinerary selection")
        selection = self.session.scalar(select(UserPlaceSelection).where(
            UserPlaceSelection.itinerary_id == itinerary_id,
            UserPlaceSelection.place_id == place_id,
        ))
        if selection:
            if exploration_id and selection.exploration_id != exploration_id:
                selection.exploration_id = exploration_id
                selection.actor_id = actor_id
                selection.selected_at = self.now_fn()
                self.session.commit()
                self.session.refresh(selection)
            return selection
        selection = UserPlaceSelection(
            id=str(uuid4()), itinerary_id=itinerary_id, place_id=place_id,
            actor_id=actor_id, exploration_id=exploration_id, selected_at=self.now_fn(),
        )
        self.session.add(selection)
        self.session.commit()
        return selection

    def set_stop_locked(
        self,
        itinerary_id: str,
        place_id: str,
        *,
        locked: bool,
        expected_revision: int,
    ) -> ItinerarySnapshot:
        """Apply an explicit user lock change as a new active immutable snapshot."""
        def change(stops: list[StopSpec]) -> list[StopSpec]:
            if not any(item.place_id == place_id for item in stops):
                raise ItineraryInvariantError("The place is not in the current itinerary")
            return [item.model_copy(update={"is_locked": locked}) if item.place_id == place_id else item for item in stops]

        return self._apply_user_state_change(itinerary_id, expected_revision, change, "stop_lock_changed")

    def mark_stop_completed(
        self,
        itinerary_id: str,
        place_id: str,
        *,
        expected_revision: int,
        commit: bool = True,
    ) -> ItinerarySnapshot:
        """Mark a stop complete by creating a new active version."""
        def change(stops: list[StopSpec]) -> list[StopSpec]:
            if not any(item.place_id == place_id for item in stops):
                raise ItineraryInvariantError("The place is not in the current itinerary")
            if any(item.place_id == place_id and item.status in {StopStatus.SKIPPED, StopStatus.REMOVED} for item in stops):
                raise ItineraryInvariantError("A skipped or removed stop cannot be completed")
            return [item.model_copy(update={
                "status": StopStatus.COMPLETED,
                "completed_at": self.now_fn(),
            }) if item.place_id == place_id else item for item in stops]

        return self._apply_user_state_change(
            itinerary_id, expected_revision, change, "stop_completed", commit=commit,
        )

    def mark_stop_in_progress(self, itinerary_id: str, place_id: str, *, expected_revision: int) -> ItinerarySnapshot:
        """Set one planned stop as the current stop in a new immutable version."""
        def change(stops: list[StopSpec]) -> list[StopSpec]:
            matching = next((item for item in stops if item.place_id == place_id), None)
            if matching is None:
                raise ItineraryInvariantError("The place is not in the current itinerary")
            if matching.status != StopStatus.PLANNED:
                raise ItineraryInvariantError("Only planned stops can become in progress")
            if any(item.status == StopStatus.IN_PROGRESS for item in stops):
                raise ItineraryInvariantError("Only one itinerary stop can be in progress")
            return [item.model_copy(update={"status": StopStatus.IN_PROGRESS}) if item.place_id == place_id else item for item in stops]

        return self._apply_user_state_change(itinerary_id, expected_revision, change, "stop_in_progress")

    def skip_stop(self, itinerary_id: str, place_id: str, *, expected_revision: int) -> ItinerarySnapshot:
        """Skip a planned stop while retaining it in version history."""
        def change(stops: list[StopSpec]) -> list[StopSpec]:
            matching = next((item for item in stops if item.place_id == place_id), None)
            if matching is None:
                raise ItineraryInvariantError("The place is not in the current itinerary")
            if matching.status != StopStatus.PLANNED:
                raise ItineraryInvariantError("Only planned stops can be skipped")
            return [item.model_copy(update={"status": StopStatus.SKIPPED}) if item.place_id == place_id else item for item in stops]

        return self._apply_user_state_change(itinerary_id, expected_revision, change, "stop_skipped")

    def accept(self, itinerary_id: str, *, actor_id: str, expected_revision: int) -> ItinerarySnapshot:
        """Atomically activate a candidate if the expected itinerary revision matches."""
        itinerary, candidate = self._require_candidate(itinerary_id, expected_revision)
        self._check_revision(itinerary, expected_revision)
        if candidate.based_on_version_number != itinerary.current_version_number:
            raise ItineraryConflict("The candidate was planned from an older current version")
        current = self.repository.current_version(itinerary)
        self._recheck_protected_stops(self.repository.stops(current.id), self.repository.stops(candidate.id))
        now = self.now_fn()
        current.status = VersionStatus.SUPERSEDED.value
        self.session.flush()
        candidate.status = VersionStatus.ACTIVE.value
        resulting_revision = expected_revision + 1
        self._advance_revision(itinerary.id, expected_revision, candidate.version_number, resulting_revision, now)
        self.session.add(UserConfirmation(
            id=str(uuid4()), itinerary_id=itinerary_id, version_id=candidate.id,
            action=ConfirmationAction.ACCEPTED.value, actor_id=actor_id,
            expected_revision=expected_revision, resulting_revision=resulting_revision,
        ))
        self.session.commit()
        return self.get_current(itinerary_id)

    def reject(self, itinerary_id: str, *, actor_id: str, expected_revision: int, note: str | None = None) -> ItinerarySnapshot:
        """Reject a candidate and keep the current version and stops unchanged."""
        itinerary, candidate = self._require_candidate(itinerary_id, expected_revision)
        self._check_revision(itinerary, expected_revision)
        candidate.status = VersionStatus.REJECTED.value
        resulting_revision = expected_revision + 1
        self._advance_revision(itinerary.id, expected_revision, itinerary.current_version_number, resulting_revision, self.now_fn())
        self.session.add(UserConfirmation(
            id=str(uuid4()), itinerary_id=itinerary_id, version_id=candidate.id,
            action=ConfirmationAction.REJECTED.value, actor_id=actor_id,
            expected_revision=expected_revision, resulting_revision=resulting_revision, note=note,
        ))
        self.session.commit()
        return self.get_current(itinerary_id)

    def undo(self, itinerary_id: str, *, actor_id: str, expected_revision: int) -> ItinerarySnapshot:
        """Restore the previous accepted snapshot as a new active version."""
        itinerary = self._require_itinerary(itinerary_id)
        self._check_revision(itinerary, expected_revision)
        if self.repository.candidate(itinerary_id):
            raise ItineraryConflict("Reject or accept the pending candidate before undo")
        current = self.repository.current_version(itinerary)
        if current.based_on_version_number is None:
            raise ItineraryInvariantError("The initial itinerary version cannot be undone")
        previous = self.repository.version(itinerary_id, current.based_on_version_number)
        if previous is None:
            raise RuntimeError("Previous itinerary version is missing")
        previous_specs = self._specs(self.repository.stops(previous.id))
        self._recheck_protected_stops(self.repository.stops(current.id), previous_specs)
        new_version = self._copy_as_active(itinerary, current, previous_specs, "undo")
        resulting_revision = expected_revision + 1
        self._advance_revision(itinerary.id, expected_revision, new_version.version_number, resulting_revision, self.now_fn())
        self.session.add(UserConfirmation(
            id=str(uuid4()), itinerary_id=itinerary_id, version_id=new_version.id,
            action=ConfirmationAction.UNDONE.value, actor_id=actor_id,
            expected_revision=expected_revision, resulting_revision=resulting_revision,
        ))
        self.session.commit()
        return self.get_current(itinerary_id)

    def transition_itinerary(self, itinerary_id: str, status: ItineraryStatus, *, expected_revision: int) -> ItinerarySnapshot:
        """Apply an allowed aggregate-state transition with optimistic concurrency."""
        itinerary = self._require_itinerary(itinerary_id)
        self._check_revision(itinerary, expected_revision)
        current = ItineraryStatus(itinerary.status)
        allowed = {
            ItineraryStatus.ACTIVE: {ItineraryStatus.PAUSED, ItineraryStatus.ARCHIVED},
            ItineraryStatus.PAUSED: {ItineraryStatus.ACTIVE, ItineraryStatus.ARCHIVED},
            ItineraryStatus.ARCHIVED: set(),
        }
        if status not in allowed[current]:
            raise ItineraryInvariantError(f"Itinerary cannot transition from {current.value} to {status.value}")
        itinerary.status = status.value
        self._advance_revision(itinerary.id, expected_revision, itinerary.current_version_number, expected_revision + 1, self.now_fn())
        self.session.commit()
        return self.get_current(itinerary_id)

    def transition_trip(self, trip_id: str, status: TripStatus) -> Trip:
        """Apply the Trip lifecycle state machine and persist the transition."""
        trip = self.repository.trip(trip_id)
        if trip is None:
            raise ItineraryInvariantError("Trip does not exist")
        current = TripStatus(trip.status)
        allowed = {
            TripStatus.DRAFT: {TripStatus.ACTIVE, TripStatus.CANCELLED},
            TripStatus.ACTIVE: {TripStatus.COMPLETED, TripStatus.CANCELLED},
            TripStatus.COMPLETED: set(),
            TripStatus.CANCELLED: set(),
        }
        if status not in allowed[current]:
            raise ItineraryInvariantError(f"Trip cannot transition from {current.value} to {status.value}")
        trip.status = status.value
        trip.updated_at = self.now_fn()
        self.session.commit()
        return trip

    def _apply_user_state_change(self, itinerary_id, expected_revision, change, reason, *, commit=True):
        itinerary = self._require_itinerary(itinerary_id)
        self._check_revision(itinerary, expected_revision)
        if self.repository.candidate(itinerary_id):
            raise ItineraryConflict("Resolve the pending candidate before changing itinerary stops")
        current = self.repository.current_version(itinerary)
        specs = change(self._specs(self.repository.stops(current.id)))
        new_version = self._copy_as_active(itinerary, current, specs, reason)
        self._advance_revision(itinerary.id, expected_revision, new_version.version_number, expected_revision + 1, self.now_fn())
        if commit:
            self.session.commit()
        return self.get_current(itinerary_id)

    def _copy_as_active(self, itinerary, current, stops, reason):
        current.status = VersionStatus.SUPERSEDED.value
        self.session.flush()
        version = ItineraryVersion(
            id=str(uuid4()), itinerary_id=itinerary.id,
            version_number=max(item.version_number for item in self.repository.history(itinerary.id)) + 1,
            based_on_version_number=current.version_number,
            status=VersionStatus.ACTIVE.value, created_by="user", change_reason=reason,
            travel_mode=current.travel_mode,
            time_budget_min=current.time_budget_min,
            start_location=current.start_location,
            created_reason=ItineraryChangeReason.MANUAL_REORDER.value,
            planning_request=current.planning_request,
            daily_plan=current.daily_plan,
        )
        self.session.add(version)
        self.session.flush()
        self._add_stops(version.id, stops)
        previous_stops = self.repository.stops(current.id)
        next_stops = self.repository.stops(version.id)
        old_by_id = {row.id: row for row in previous_stops}
        new_by_place = {row.place_id: row for row in next_stops}
        from city_quest.db.models.itinerary import RouteSegment
        for segment in self.repository.route_segments(current.id):
            from_place = old_by_id[segment.from_stop_id].place_id
            to_place = old_by_id[segment.to_stop_id].place_id
            if from_place not in new_by_place or to_place not in new_by_place:
                continue
            self.session.add(RouteSegment(
                id=str(uuid4()), itinerary_version_id=version.id,
                sequence_number=segment.sequence_number,
                from_stop_id=new_by_place[from_place].id, to_stop_id=new_by_place[to_place].id,
                travel_mode=segment.travel_mode, distance_m=segment.distance_m,
                duration_s=segment.duration_s, geometry=segment.geometry,
                coordinate_system=segment.coordinate_system, provider_name=segment.provider_name,
                is_mock=segment.is_mock,
            ))
        return version

    def _advance_revision(self, itinerary_id, expected_revision, version_number, resulting_revision, now):
        result = self.session.execute(update(Itinerary).where(
            Itinerary.id == itinerary_id,
            Itinerary.state_revision == expected_revision,
        ).values(
            state_revision=resulting_revision,
            current_version_number=version_number,
            updated_at=now,
        ))
        if result.rowcount != 1:
            self.session.rollback()
            raise ItineraryConflict("The itinerary changed concurrently. Reload and retry.")

    def _validate_candidate(
        self,
        current_rows,
        proposed: list[StopSpec],
        *,
        explicit_removals: set[str] | None = None,
    ) -> None:
        explicit_removals = explicit_removals or set()
        proposed_ids = [item.place_id for item in proposed]
        if len(proposed_ids) != len(set(proposed_ids)):
            raise ItineraryInvariantError("A place cannot occur twice in one itinerary version")
        current = {row.place_id: (index + 1, row) for index, row in enumerate(current_rows)}
        proposed_by_id = {
            item.place_id: (index + 1, item)
            for index, item in enumerate(proposed)
            if item.status != StopStatus.REMOVED
        }
        for place_id, (old_sequence, row) in current.items():
            candidate = proposed_by_id.get(place_id)
            if row.status in {StopStatus.COMPLETED.value, StopStatus.IN_PROGRESS.value}:
                expected_status = StopStatus(row.status)
                if candidate is None or candidate[0] != old_sequence or candidate[1].status != expected_status:
                    raise ItineraryInvariantError("In-progress and completed stops cannot be removed, moved, or changed")
            if row.is_locked and (candidate is None or candidate[0] != old_sequence):
                raise ItineraryInvariantError("Locked stops cannot be removed or moved")
            if place_id in explicit_removals and (
                row.is_locked or row.status in {StopStatus.COMPLETED.value, StopStatus.IN_PROGRESS.value}
            ):
                raise ItineraryInvariantError("Completed, in-progress, or locked stops cannot be explicitly removed")
            if row.original_user_selection and candidate is None and place_id not in explicit_removals:
                raise ItineraryInvariantError("Original user-selected stops cannot be removed")
        if explicit_removals - set(current):
            raise ItineraryInvariantError("An explicit removal must identify a stop in the selected base version")
        self._recheck_protected_stops(current_rows, proposed, explicit_removals=explicit_removals)
        if current_rows:
            version = self.session.get(ItineraryVersion, current_rows[0].itinerary_version_id)
            if version is not None:
                selected_ids = set(self.session.scalars(select(UserPlaceSelection.place_id).where(
                    UserPlaceSelection.itinerary_id == version.itinerary_id,
                    UserPlaceSelection.place_id.in_([row.place_id for row in current_rows]),
                )))
                proposed_ids = {item.place_id for item in proposed if item.status != StopStatus.REMOVED}
                if not selected_ids.issubset(proposed_ids | explicit_removals):
                    raise ItineraryInvariantError("User-selected stops cannot be removed from the itinerary")

    @staticmethod
    def _recheck_protected_stops(current_rows, proposed, *, explicit_removals: set[str] | None = None):
        explicit_removals = explicit_removals or set()
        proposed_by_id = {
            item.place_id: (index + 1, item)
            for index, item in enumerate(proposed)
            if item.status != StopStatus.REMOVED
        }
        for index, row in enumerate(current_rows, start=1):
            candidate = proposed_by_id.get(row.place_id)
            if row.status == StopStatus.COMPLETED.value and (
                candidate is None or candidate[0] != index or candidate[1].status != StopStatus.COMPLETED
            ):
                raise ItineraryInvariantError("Completed stops cannot be removed, moved, or changed")
            if row.status == StopStatus.IN_PROGRESS.value and (
                candidate is None or candidate[0] != index or candidate[1].status != StopStatus.IN_PROGRESS
            ):
                raise ItineraryInvariantError("The in-progress stop must remain the current stop")
            if row.is_locked and (candidate is None or candidate[0] != index or not candidate[1].is_locked):
                raise ItineraryInvariantError("Locked stops cannot be removed, moved, or unlocked by replanning")
            if row.original_user_selection and (
                candidate is None
                or not candidate[1].original_user_selection
                or candidate[1].selection_source != SelectionSource.USER
            ) and row.place_id not in explicit_removals:
                raise ItineraryInvariantError("Original user-selected stops cannot be removed or reclassified")

    def _require_selected_discoveries(self, itinerary_id, specs):
        discoveries = [item for item in specs if item.selection_source == SelectionSource.DISCOVERY]
        for item in discoveries:
            selection = self.session.scalar(select(UserPlaceSelection).where(
                UserPlaceSelection.itinerary_id == itinerary_id,
                UserPlaceSelection.place_id == item.place_id,
            ))
            if selection is None or selection.exploration_id is None:
                raise ItineraryInvariantError("A discovered place must be explicitly selected before entering an itinerary")
            discovery = self.session.scalar(select(PlaceDiscovery).where(
                PlaceDiscovery.exploration_id == selection.exploration_id,
                PlaceDiscovery.place_id == item.place_id,
            ))
            if discovery is None or discovery.status != DiscoveryStatus.SELECTED.value:
                raise ItineraryInvariantError("A discovered place must be explicitly selected before entering an itinerary")

    def _require_no_unselected_discoveries(self, place_ids):
        discoveries = list(self.session.scalars(select(PlaceDiscovery).where(PlaceDiscovery.place_id.in_(place_ids))))
        for discovery in discoveries:
            if discovery.status != DiscoveryStatus.SELECTED.value:
                raise ItineraryInvariantError("A discovered place must be explicitly selected before entering an itinerary")

    def _require_user_selections(self, itinerary_id, place_ids):
        agent_selected = set(self.session.scalars(select(ItineraryStop.place_id).join(
            ItineraryVersion, ItineraryVersion.id == ItineraryStop.itinerary_version_id,
        ).where(
            ItineraryVersion.itinerary_id == itinerary_id,
            ItineraryStop.place_id.in_(place_ids),
            ItineraryStop.selection_source == SelectionSource.AGENT.value,
        )))
        required_ids = set(place_ids) - agent_selected
        selected = set(self.session.scalars(select(UserPlaceSelection.place_id).where(
            UserPlaceSelection.itinerary_id == itinerary_id,
            UserPlaceSelection.place_id.in_(required_ids),
        )))
        if selected != required_ids:
            raise ItineraryInvariantError("Every itinerary stop must have a recorded explicit user selection")

    def _record_user_selections(self, itinerary_id, place_ids, actor_id):
        for place_id in place_ids:
            self.session.add(UserPlaceSelection(
                id=str(uuid4()), itinerary_id=itinerary_id, place_id=place_id,
                actor_id=actor_id, selected_at=self.now_fn(),
            ))

    def _require_places(self, place_ids):
        from sqlalchemy import select

        found = set(self.session.scalars(select(Place.id).where(Place.id.in_(place_ids), Place.is_active.is_(True))))
        if found != set(place_ids):
            raise ItineraryInvariantError("Every itinerary stop must reference an active Place")

    def _require_itinerary(self, itinerary_id):
        itinerary = self.repository.itinerary(itinerary_id)
        if itinerary is None:
            raise ItineraryInvariantError("Itinerary does not exist")
        return itinerary

    def _require_candidate(self, itinerary_id, expected_revision):
        itinerary = self._require_itinerary(itinerary_id)
        self._check_revision(itinerary, expected_revision)
        candidate = self.repository.candidate(itinerary_id)
        if candidate is None:
            raise ItineraryInvariantError("There is no candidate version awaiting confirmation")
        return itinerary, candidate

    @staticmethod
    def _check_revision(itinerary, expected_revision):
        if itinerary.state_revision != expected_revision:
            raise ItineraryConflict("The itinerary changed concurrently. Reload and retry.")

    def _add_stops(self, version_id, specs):
        for index, spec in enumerate(specs, start=1):
            self.session.add(ItineraryStop(
                id=str(uuid4()), itinerary_version_id=version_id,
                place_id=spec.place_id, sequence_number=index,
                status=spec.status.value, is_locked=spec.is_locked,
                original_user_selection=spec.original_user_selection,
                selection_source=spec.selection_source.value,
                arrival_time_estimate=spec.arrival_time_estimate,
                visit_duration_estimate_min=spec.visit_duration_estimate_min,
                route_distance_from_previous_m=spec.route_distance_from_previous_m,
                route_duration_from_previous_min=spec.route_duration_from_previous_min,
                added_by=spec.added_by,
                completed_at=spec.completed_at,
            ))
        self.session.flush()

    def _add_route_segments(self, version_id: str, segments: list[RouteSegmentSpec], specs: list[StopSpec]) -> None:
        """Persist only provider-measured legs for a candidate version."""
        from city_quest.db.models.itinerary import RouteSegment

        if not segments:
            return
        stop_ids = {spec.place_id for spec in specs}
        if any(segment.from_place_id not in stop_ids or segment.to_place_id not in stop_ids for segment in segments):
            raise ItineraryInvariantError("A route segment must reference stops in the proposed version")
        stop_rows = {row.place_id: row.id for row in self.repository.stops(version_id)}
        for sequence, segment in enumerate(segments, start=1):
            self.session.add(RouteSegment(
                id=str(uuid4()), itinerary_version_id=version_id, sequence_number=sequence,
                from_stop_id=stop_rows[segment.from_place_id], to_stop_id=stop_rows[segment.to_place_id],
                travel_mode=segment.travel_mode, distance_m=segment.distance_m,
                duration_s=segment.duration_s,
                geometry=[point.model_dump(mode="json") for point in segment.geometry],
                coordinate_system=segment.coordinate_system, provider_name=segment.provider_name,
                is_mock=segment.is_mock,
            ))
        self.session.flush()

    @staticmethod
    def _specs(rows):
        return [StopSpec(
            place_id=row.place_id, status=StopStatus(row.status), is_locked=row.is_locked,
            original_user_selection=row.original_user_selection,
            selection_source=SelectionSource(row.selection_source),
            arrival_time_estimate=row.arrival_time_estimate,
            visit_duration_estimate_min=row.visit_duration_estimate_min,
            route_distance_from_previous_m=row.route_distance_from_previous_m,
            route_duration_from_previous_min=row.route_duration_from_previous_min,
            added_by=row.added_by,
            completed_at=row.completed_at,
        ) for row in rows]

    def _snapshot(self, itinerary, version):
        route_segments = []
        stops_by_id = {row.id: row.place_id for row in self.repository.stops(version.id)}
        for segment in self.repository.route_segments(version.id):
            geometry = [
                {"longitude": point["longitude"], "latitude": point["latitude"],
                 "coordinate_system": point["coordinate_system"]}
                for point in (segment.geometry or [])
            ] if segment.geometry else None
            route_segments.append(RouteSegmentSnapshot(
                sequence_number=segment.sequence_number,
                from_place_id=stops_by_id[segment.from_stop_id], to_place_id=stops_by_id[segment.to_stop_id],
                travel_mode=segment.travel_mode, distance_m=segment.distance_m,
                duration_s=segment.duration_s, geometry=geometry,
                coordinate_system=segment.coordinate_system, provider_name=segment.provider_name,
                is_mock=segment.is_mock,
            ))
        trip = self.repository.trip(itinerary.trip_id)
        stop_specs = self._specs(self.repository.stops(version.id))
        place_ids = [item.place_id for item in stop_specs]
        places_by_id = {
            place.id: place
            for place in self.session.scalars(select(Place).where(Place.id.in_(place_ids)))
        } if place_ids else {}
        stops = [
            ItineraryStopSnapshot(
                **spec.model_dump(),
                place_name=(
                    places_by_id[spec.place_id].name
                    if spec.place_id in places_by_id
                    else "地点资料暂缺"
                ),
            )
            for spec in stop_specs
        ]
        return ItinerarySnapshot(
            itinerary_id=itinerary.id, trip_id=itinerary.trip_id,
            title=trip.title if trip else "",
            version_id=version.id, version_number=version.version_number,
            based_on_version_number=version.based_on_version_number,
            status=VersionStatus(version.status), itinerary_status=ItineraryStatus(itinerary.status),
            state_revision=itinerary.state_revision, stops=stops,
            travel_mode=version.travel_mode,
            time_budget_min=version.time_budget_min,
            start_location=version.start_location,
            created_reason=ItineraryChangeReason(version.created_reason),
            route_segments=route_segments,
            planning_request=self._public_planning_request(version.planning_request),
            daily_plan=version.daily_plan or [],
            created_at=version.created_at or self.now_fn(),
        )

    @staticmethod
    def _public_planning_request(value: dict | None) -> dict | None:
        """Hide removed legacy finance inputs while keeping old itinerary rows readable."""
        if value is None:
            return None
        legacy_budget_fields = {
            "budget_amount", "currency", "budget_level", "budget_scope", "include_tickets",
            "include_food", "include_transport", "include_intercity_transport", "include_accommodation",
            "include_activities", "include_shopping", "user_provided_costs",
        }
        return {key: item for key, item in value.items() if key not in legacy_budget_fields}
