"""F2 orchestration for atomic trail writes and post-commit discovery."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from city_quest.core.config import Settings
from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.db.models.exploration import ExplorationSession
from city_quest.domain.discovery import DiscoverySettings
from city_quest.domain.exploration import (
    CreateExplorationRequest,
    DemoMoveRequest,
    DemoTeleportRequest,
    DevicePositionUpdate,
    DiscoveryUpdateSummary,
    ExplorationSessionSnapshot,
    SessionRevisionRequest,
    SwitchExplorationModeRequest,
    TrailPointSnapshot,
)
from city_quest.domain.arrivals import ArrivalWorkflowResult
from city_quest.providers.places.base import PlacesProvider
from city_quest.repositories.explorations import ExplorationRepository
from city_quest.services.discovery import DiscoveryService
from city_quest.services.explorations import ExplorationService
from city_quest.services.trails import TrailService
from city_quest.services.arrivals import ArrivalService

logger = logging.getLogger(__name__)


class ExplorationTrackingService:
    """Coordinate F1 session updates, shared TrailService, and D3 discovery.

    Session revision and TrailPoint commit in one SQLite transaction. Discovery
    runs after that commit, so an unavailable map Provider cannot roll back the
    accepted position or trail. Failed searches do not advance D3's successful
    search center/time, allowing a later location update to retry under D3's
    existing movement threshold and cooldown rules.
    """

    def __init__(
        self,
        session: Session,
        settings: Settings,
        places_provider: PlacesProvider,
        *,
        discovery_settings: DiscoverySettings | None = None,
        agent_runtime=None,
        itinerary_workflow_factory=None,
        now_fn=None,
    ) -> None:
        self.session = session
        self.repository = ExplorationRepository(session)
        self.trails = TrailService(session)
        self.explorations = ExplorationService(
            session, settings, trail_service=self.trails,
        )
        self.discovery = DiscoveryService(
            session,
            places_provider,
            settings=discovery_settings or DiscoverySettings(),
            now_fn=now_fn,
        )
        self.arrivals = ArrivalService(
            session,
            itinerary_workflow_factory=itinerary_workflow_factory or (
                lambda active_session: agent_runtime.build_itinerary_workflow(active_session)
            ) if agent_runtime is not None or itinerary_workflow_factory is not None else None,
            now_fn=now_fn,
        )

    def create(self, request: CreateExplorationRequest) -> ExplorationSessionSnapshot:
        return self.explorations.create(request)

    def get(self, session_id: str) -> ExplorationSessionSnapshot:
        snapshot = self.explorations.get(session_id)
        return snapshot.model_copy(update={"latest_trail_point": self.trails.latest(session_id)})

    async def update_device_position(
        self,
        session_id: str,
        update: DevicePositionUpdate,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> ExplorationSessionSnapshot:
        snapshot = self.explorations.update_device_position(session_id, update)
        return await self._discover_after_position(
            snapshot, request_id=request_id, correlation_id=correlation_id,
        )

    async def move_demo(
        self,
        session_id: str,
        request: DemoMoveRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> ExplorationSessionSnapshot:
        snapshot = self.explorations.move_demo(
            session_id, request.direction,
            expected_revision=request.expected_revision,
        )
        return await self._discover_after_position(
            snapshot, request_id=request_id, correlation_id=correlation_id,
        )

    def pause_demo(self, session_id: str, request: SessionRevisionRequest) -> ExplorationSessionSnapshot:
        return self.explorations.pause_demo(session_id, expected_revision=request.expected_revision)

    def resume_demo(self, session_id: str, request: SessionRevisionRequest) -> ExplorationSessionSnapshot:
        return self.explorations.resume_demo(session_id, expected_revision=request.expected_revision)

    def reset_demo(self, session_id: str, request: SessionRevisionRequest) -> ExplorationSessionSnapshot:
        return self._discontinuity_result(self.explorations.reset_demo(
            session_id, expected_revision=request.expected_revision,
        ))

    def teleport_demo(self, session_id: str, request: DemoTeleportRequest) -> ExplorationSessionSnapshot:
        return self._discontinuity_result(self.explorations.teleport_demo(
            session_id, request.target, expected_revision=request.expected_revision,
        ))

    def switch_mode(self, session_id: str, request: SwitchExplorationModeRequest) -> ExplorationSessionSnapshot:
        snapshot = self.explorations.switch_mode(session_id, request)
        return snapshot.model_copy(update={"latest_trail_point": self.trails.latest(session_id)})

    def list_trail(self, session_id: str, *, after_sequence: int, limit: int) -> list[TrailPointSnapshot]:
        self._require_session(session_id)
        return self.trails.list(session_id, after_sequence=after_sequence, limit=limit)

    def clear_trail(self, session_id: str) -> dict[str, int | str]:
        """Delete only one validated session's trail in a single database transaction."""
        self._require_session(session_id)
        try:
            deleted_count = self.trails.delete_session_points_in_transaction(session_id)
            self.session.commit()
        except Exception:
            self.session.rollback()
            logger.exception("Failed to clear exploration trail", extra={"error_code": "trail_clear_failed"})
            raise ApplicationError(
                ErrorCode.SERVICE_UNAVAILABLE,
                "Trail clearing failed. Existing trail data was preserved.",
                status_code=503,
            )
        return {"session_id": session_id, "deleted_count": deleted_count}

    def list_arrivals(self, session_id: str):
        return self.arrivals.list_events(session_id)

    async def trigger_manual_arrival(
        self,
        session_id: str,
        place_id: str,
        *,
        expected_revision: int,
        request_id: str,
        correlation_id: str,
    ) -> ArrivalWorkflowResult:
        return await self.arrivals.trigger_demo_manual(
            session_id, place_id, expected_revision=expected_revision,
            request_id=request_id, correlation_id=correlation_id,
        )

    async def _discover_after_position(
        self,
        snapshot: ExplorationSessionSnapshot,
        *,
        request_id: str | None,
        correlation_id: str | None,
    ) -> ExplorationSessionSnapshot:
        fix = snapshot.current_position
        trail_point = snapshot.latest_trail_point
        if fix is None or trail_point is None or not snapshot.trail_point_created:
            return snapshot.model_copy(update={
                "discovery_summary": DiscoveryUpdateSummary(
                    attempted=False, triggered=False, reason="no_new_trail_point",
                ),
            })
        if trail_point.is_discontinuity:
            return await self._process_arrival(
                self._discontinuity_result(snapshot), request_id=request_id,
                correlation_id=correlation_id,
            )

        session = self._require_session(snapshot.session_id)
        try:
            decision, candidates = await self.discovery.discover(
                snapshot.session_id,
                fix.point,
                position_source=fix.source.value,
                city=session.city_id,
                request_id=request_id,
                correlation_id=correlation_id,
            )
            triggered = decision.reason == "search_executed"
            updated_snapshot = snapshot.model_copy(update={
                "discovery_summary": DiscoveryUpdateSummary(
                    attempted=decision.should_search,
                    triggered=triggered,
                    reason=decision.reason,
                    distance_since_last_search_m=decision.distance_since_last_search_m,
                    cooldown_remaining_seconds=decision.cooldown_remaining_seconds,
                    candidates=candidates,
                    is_mock=any(candidate.is_mock for candidate in candidates),
                ),
            })
            return await self._process_arrival(
                updated_snapshot, request_id=request_id, correlation_id=correlation_id,
            )
        except ApplicationError as error:
            updated_snapshot = snapshot.model_copy(update={
                "discovery_summary": DiscoveryUpdateSummary(
                    attempted=True,
                    triggered=False,
                    reason="provider_error",
                    error_code=error.code.value,
                ),
            })
            return await self._process_arrival(
                updated_snapshot, request_id=request_id, correlation_id=correlation_id,
            )
        except Exception:
            logger.exception(
                "Discovery failed after position and trail were committed",
                extra={"correlation_id": correlation_id, "error_code": ErrorCode.PROVIDER_UNAVAILABLE.value},
            )
            updated_snapshot = snapshot.model_copy(update={
                "discovery_summary": DiscoveryUpdateSummary(
                    attempted=True,
                    triggered=False,
                    reason="provider_error",
                    error_code=ErrorCode.PROVIDER_UNAVAILABLE.value,
                ),
            })
            return await self._process_arrival(
                updated_snapshot, request_id=request_id, correlation_id=correlation_id,
            )

    async def _process_arrival(
        self,
        snapshot: ExplorationSessionSnapshot,
        *,
        request_id: str | None,
        correlation_id: str | None,
    ) -> ExplorationSessionSnapshot:
        fix = snapshot.current_position
        if fix is None:
            return snapshot
        result = await self.arrivals.process_position(
            snapshot.session_id,
            fix,
            is_discontinuity=bool(snapshot.latest_trail_point and snapshot.latest_trail_point.is_discontinuity),
            request_id=request_id or "position-update",
            correlation_id=correlation_id or request_id or "position-update",
        )
        return snapshot.model_copy(update={"arrival_summary": result.model_dump(mode="json")})

    @staticmethod
    def _discontinuity_result(snapshot: ExplorationSessionSnapshot) -> ExplorationSessionSnapshot:
        return snapshot.model_copy(update={
            "discovery_summary": DiscoveryUpdateSummary(
                attempted=False,
                triggered=False,
                reason="discontinuity_position",
            ),
        })

    def _require_session(self, session_id: str) -> ExplorationSession:
        row = self.repository.get(session_id)
        if row is None:
            raise ApplicationError(
                ErrorCode.EXPLORATION_NOT_FOUND,
                "The exploration session does not exist.",
                status_code=404,
            )
        return row

