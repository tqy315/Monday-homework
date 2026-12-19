"""Unified normal GPS and teacher-demo position state management."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from geographiclib.geodesic import Geodesic
from sqlalchemy.orm import Session

from city_quest.core.config import Settings
from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.db.models.exploration import ExplorationSession
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.domain.exploration import (
    CreateExplorationRequest,
    DevicePositionUpdate,
    ExplorationMode,
    ExplorationSessionSnapshot,
    ExplorationStatus,
    MoveDirection,
    PositionFix,
    PositionSource,
    SwitchExplorationModeRequest,
    TrailPointSnapshot,
)
from city_quest.repositories.explorations import ExplorationRepository
from city_quest.domain.discovery import distance_m
from city_quest.services.trails import TrailService


MAX_DEVICE_FIX_AGE = timedelta(minutes=15)
MAX_CLOCK_SKEW = timedelta(seconds=60)
MAX_CONTINUOUS_GPS_JUMP_M = 5_000
SAME_LOCATION_TRAIL_DEDUP_M = 0.05


class ExplorationService:
    """Validate location provenance, move demo positions, and persist one snapshot.

    Normal fixes retain the client's original coordinate values and declared
    coordinate system. Coordinate conversion happens only when a consumer asks
    for another system. Demo movement converts to WGS84 for meter-based motion,
    then converts back to the session's declared system before saving.
    """

    def __init__(
        self,
        session: Session,
        settings: Settings,
        *,
        transformer: CoordinateTransformer | None = None,
        trail_service: TrailService | None = None,
        now_fn=None,
    ) -> None:
        self.repository = ExplorationRepository(session)
        self.settings = settings
        self.transformer = transformer or CoordinateTransformer()
        self.trail_service = trail_service
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    def create(self, request: CreateExplorationRequest) -> ExplorationSessionSnapshot:
        now = self.now_fn()
        if request.itinerary_id is not None:
            from city_quest.services.itineraries import ItineraryService

            ItineraryService(self.repository.session).validate_exploration_link(
                request.itinerary_id,
                owner_id=request.owner_id,
                city_id=request.city_id,
            )
        if request.mode == ExplorationMode.NORMAL:
            row = self.repository.create(
                owner_id=request.owner_id,
                city_id=request.city_id,
                itinerary_id=request.itinerary_id,
                mode=ExplorationMode.NORMAL.value,
                status=ExplorationStatus.AWAITING_LOCATION.value,
                current_position=None,
                demo_start_location=None,
                demo_move_step_m=self.settings.demo_move_step_m,
            )
            return self._snapshot(row)

        start = request.demo_start_location
        if start is None:
            raise ApplicationError(
                ErrorCode.INVALID_LOCATION,
                "Teacher demo mode requires an explicit demo start location.",
                status_code=422,
            )
        initial_fix = PositionFix(
            point=start,
            source=PositionSource.DEMO_START,
            captured_at=now,
            received_at=now,
            is_mock=True,
        )
        row = self.repository.create(
            owner_id=request.owner_id,
            city_id=request.city_id,
            itinerary_id=request.itinerary_id,
            mode=ExplorationMode.TEACHER_DEMO.value,
            status=ExplorationStatus.ACTIVE.value,
            current_position=initial_fix.model_dump(mode="json"),
            demo_start_location=start.model_dump(mode="json"),
            demo_move_step_m=self.settings.demo_move_step_m,
            commit=self.trail_service is None,
        )
        latest = None
        if self.trail_service:
            latest = self.trail_service.append_in_transaction(
                row.id, initial_fix, is_discontinuity=False,
            )
            self.repository.session.commit()
            self.repository.session.refresh(row)
        return self._snapshot(
            row, latest_trail_point=latest, trail_point_created=latest is not None,
        )

    def get(self, session_id: str) -> ExplorationSessionSnapshot:
        return self._snapshot(self._require_session(session_id))

    def update_device_position(
        self,
        session_id: str,
        update: DevicePositionUpdate,
    ) -> ExplorationSessionSnapshot:
        row = self._require_session(session_id)
        if row.mode != ExplorationMode.NORMAL.value:
            raise self._state_error("Device GPS updates are available only in normal mode.")
        if row.status not in {ExplorationStatus.AWAITING_LOCATION.value, ExplorationStatus.ACTIVE.value}:
            raise self._state_error("This exploration session is not accepting location updates.")

        now = self.now_fn()
        captured_at = update.captured_at.astimezone(timezone.utc)
        if captured_at > now + MAX_CLOCK_SKEW:
            raise ApplicationError(
                ErrorCode.INVALID_LOCATION,
                "The device location timestamp is too far in the future.",
                status_code=422,
            )
        if captured_at < now - MAX_DEVICE_FIX_AGE:
            raise ApplicationError(
                ErrorCode.STALE_LOCATION,
                "The device location is too old to update this session.",
                status_code=409,
            )
        if row.current_position:
            previous = PositionFix.model_validate(row.current_position)
            if captured_at <= previous.captured_at.astimezone(timezone.utc):
                raise ApplicationError(
                    ErrorCode.STALE_LOCATION,
                    "An older or duplicate device location cannot replace the current position.",
                    status_code=409,
                )

        fix = PositionFix(
            point=update.point,
            source=PositionSource.DEVICE_GPS,
            accuracy_m=update.accuracy_m,
            captured_at=captured_at,
            received_at=now,
            is_mock=False,
        )
        next_status = ExplorationStatus.ACTIVE.value
        return self._save(row, update.expected_revision, current_position=fix, status=next_status)

    def move_demo(
        self,
        session_id: str,
        direction: MoveDirection,
        *,
        expected_revision: int,
    ) -> ExplorationSessionSnapshot:
        row = self._require_demo_active(session_id)
        current = self._current_position(row)
        session_system = self._demo_coordinate_system(row)
        canonical = self.transformer.convert(current.point, CoordinateSystem.WGS84)
        azimuth = {
            MoveDirection.NORTH: 0,
            MoveDirection.EAST: 90,
            MoveDirection.SOUTH: 180,
            MoveDirection.WEST: 270,
        }[direction]
        moved = Geodesic.WGS84.Direct(
            canonical.latitude,
            canonical.longitude,
            azimuth,
            row.demo_move_step_m,
        )
        next_wgs84 = GeoPoint(
            longitude=moved["lon2"], latitude=moved["lat2"],
            coordinate_system=CoordinateSystem.WGS84,
        )
        next_point = self.transformer.convert(next_wgs84, session_system)
        return self._save(
            row, expected_revision,
            current_position=self._demo_fix(next_point, PositionSource.DEMO_KEYBOARD),
        )

    def pause_demo(self, session_id: str, *, expected_revision: int) -> ExplorationSessionSnapshot:
        row = self._require_demo_active(session_id)
        return self._save(row, expected_revision, status=ExplorationStatus.PAUSED.value)

    def resume_demo(self, session_id: str, *, expected_revision: int) -> ExplorationSessionSnapshot:
        row = self._require_session(session_id)
        if row.mode != ExplorationMode.TEACHER_DEMO.value or row.status != ExplorationStatus.PAUSED.value:
            raise self._state_error("Only a paused teacher demo session can be resumed.")
        return self._save(row, expected_revision, status=ExplorationStatus.ACTIVE.value)

    def reset_demo(self, session_id: str, *, expected_revision: int) -> ExplorationSessionSnapshot:
        row = self._require_demo_mutable(session_id)
        start = self._demo_start(row)
        fix = self._demo_fix(start, PositionSource.DEMO_RESET)
        return self._save(row, expected_revision, current_position=fix, is_discontinuity=True)

    def teleport_demo(
        self,
        session_id: str,
        target: GeoPoint,
        *,
        expected_revision: int,
    ) -> ExplorationSessionSnapshot:
        row = self._require_demo_mutable(session_id)
        system = self._demo_coordinate_system(row)
        if target.coordinate_system != system:
            raise ApplicationError(
                ErrorCode.INVALID_LOCATION,
                f"Demo teleport coordinates must use the session coordinate system {system.value}.",
                status_code=422,
            )
        return self._save(
            row,
            expected_revision,
            current_position=self._demo_fix(target, PositionSource.DEMO_TELEPORT),
            is_discontinuity=True,
        )

    def switch_mode(
        self,
        session_id: str,
        request: SwitchExplorationModeRequest,
    ) -> ExplorationSessionSnapshot:
        """Allow mode changes only before GPS starts or from a paused demo.

        Switching to normal always clears the demo position and waits for a new
        client GPS fix, preventing demo coordinates from being relabeled as GPS.
        """
        row = self._require_session(session_id)
        if row.mode == request.mode.value:
            raise self._state_error("The exploration session is already using that mode.")
        if request.mode == ExplorationMode.TEACHER_DEMO:
            if not (
                row.mode == ExplorationMode.NORMAL.value
                and row.status == ExplorationStatus.AWAITING_LOCATION.value
                and row.current_position is None
            ):
                raise self._state_error("A normal session can switch to demo only before its first GPS fix.")
            start = request.demo_start_location
            if start is None:
                raise ApplicationError(
                    ErrorCode.INVALID_LOCATION,
                    "Teacher demo mode requires an explicit demo start location.",
                    status_code=422,
                )
            fix = self._demo_fix(start, PositionSource.DEMO_START)
            updated = self.repository.compare_and_set(
                row.id, request.expected_revision,
                current_position=fix.model_dump(mode="json"), update_position=True,
                status=ExplorationStatus.ACTIVE.value,
                mode=ExplorationMode.TEACHER_DEMO.value,
                demo_start_location=start.model_dump(mode="json"),
                update_demo_start_location=True,
                commit=self.trail_service is None,
            )
            if updated is not None and self.trail_service:
                try:
                    self.trail_service.append_in_transaction(row.id, fix, is_discontinuity=False)
                    self.repository.session.commit()
                    self.repository.session.refresh(updated)
                except Exception:
                    self.repository.session.rollback()
                    raise
        else:
            if not (
                row.mode == ExplorationMode.TEACHER_DEMO.value
                and row.status == ExplorationStatus.PAUSED.value
            ):
                raise self._state_error("A teacher demo can switch to normal only while paused.")
            updated = self.repository.compare_and_set(
                row.id, request.expected_revision,
                current_position=None, update_position=True,
                status=ExplorationStatus.AWAITING_LOCATION.value,
                mode=ExplorationMode.NORMAL.value,
                demo_start_location=None,
                update_demo_start_location=True,
            )
        if updated is None:
            raise self._conflict_error()
        return self._snapshot(
            updated,
            latest_trail_point=self.trail_service.latest(row.id) if self.trail_service else None,
            trail_point_created=(request.mode == ExplorationMode.TEACHER_DEMO and self.trail_service is not None),
        )

    def _save(
        self,
        row: ExplorationSession,
        expected_revision: int,
        *,
        current_position: PositionFix | None = None,
        status: str | None = None,
        is_discontinuity: bool = False,
        mode: str | None = None,
        demo_start_location: GeoPoint | None = None,
        update_demo_start_location: bool = False,
    ) -> ExplorationSessionSnapshot:
        if row.state_revision != expected_revision:
            raise self._conflict_error()
        should_add_trail = current_position is not None and self.trail_service is not None
        if should_add_trail and row.current_position:
            previous_fix = PositionFix.model_validate(row.current_position)
            previous_wgs84 = self.transformer.convert(previous_fix.point, CoordinateSystem.WGS84)
            next_wgs84 = self.transformer.convert(current_position.point, CoordinateSystem.WGS84)
            displacement_m = distance_m(previous_wgs84, next_wgs84)
            if row.mode == ExplorationMode.NORMAL.value and displacement_m > MAX_CONTINUOUS_GPS_JUMP_M:
                is_discontinuity = True
            if displacement_m < SAME_LOCATION_TRAIL_DEDUP_M:
                should_add_trail = False
        updated = self.repository.compare_and_set(
            row.id,
            expected_revision,
            current_position=current_position.model_dump(mode="json") if current_position else None,
            update_position=current_position is not None,
            status=status,
            mode=mode,
            demo_start_location=(
                demo_start_location.model_dump(mode="json") if demo_start_location else None
            ),
            update_demo_start_location=update_demo_start_location,
            commit=not should_add_trail,
        )
        if updated is None:
            raise self._conflict_error()
        latest_trail_point = None
        if self.trail_service:
            try:
                if should_add_trail and current_position is not None:
                    latest_trail_point = self.trail_service.append_in_transaction(
                        row.id, current_position, is_discontinuity=is_discontinuity,
                    )
                    self.repository.session.commit()
                    self.repository.session.refresh(updated)
                else:
                    latest_trail_point = self.trail_service.latest(row.id)
            except Exception:
                self.repository.session.rollback()
                raise
        return self._snapshot(
            updated,
            latest_trail_point=latest_trail_point,
            trail_point_created=latest_trail_point is not None and should_add_trail,
        )

    def _require_session(self, session_id: str) -> ExplorationSession:
        row = self.repository.get(session_id)
        if row is None:
            raise ApplicationError(
                ErrorCode.EXPLORATION_NOT_FOUND,
                "The exploration session does not exist.",
                status_code=404,
            )
        return row

    def _require_demo_active(self, session_id: str) -> ExplorationSession:
        row = self._require_session(session_id)
        if row.mode != ExplorationMode.TEACHER_DEMO.value or row.status != ExplorationStatus.ACTIVE.value:
            raise self._state_error("Movement is available only in an active teacher demo session.")
        return row

    def _require_demo_mutable(self, session_id: str) -> ExplorationSession:
        row = self._require_session(session_id)
        if row.mode != ExplorationMode.TEACHER_DEMO.value or row.status not in {
            ExplorationStatus.ACTIVE.value, ExplorationStatus.PAUSED.value,
        }:
            raise self._state_error("This teacher demo session cannot change its position.")
        return row

    def _current_position(self, row: ExplorationSession) -> PositionFix:
        if not row.current_position:
            raise self._state_error("The exploration session has no current position.")
        return PositionFix.model_validate(row.current_position)

    def _demo_start(self, row: ExplorationSession) -> GeoPoint:
        if not row.demo_start_location:
            raise self._state_error("This teacher demo session has no reset location.")
        return GeoPoint.model_validate(row.demo_start_location)

    def _demo_coordinate_system(self, row: ExplorationSession) -> CoordinateSystem:
        return CoordinateSystem(self._demo_start(row).coordinate_system)

    def _demo_fix(self, point: GeoPoint, source: PositionSource) -> PositionFix:
        now = self.now_fn()
        return PositionFix(
            point=point, source=source, captured_at=now, received_at=now, is_mock=True,
        )

    @staticmethod
    def _snapshot(
        row: ExplorationSession,
        *,
        latest_trail_point: TrailPointSnapshot | None = None,
        trail_point_created: bool = False,
    ) -> ExplorationSessionSnapshot:
        return ExplorationSessionSnapshot(
            session_id=row.id,
            owner_id=row.owner_id,
            city_id=row.city_id,
            itinerary_id=row.itinerary_id,
            mode=ExplorationMode(row.mode),
            status=ExplorationStatus(row.status),
            current_position=PositionFix.model_validate(row.current_position) if row.current_position else None,
            demo_start_location=GeoPoint.model_validate(row.demo_start_location) if row.demo_start_location else None,
            demo_move_step_m=row.demo_move_step_m,
            state_revision=row.state_revision,
            created_at=row.created_at,
            updated_at=row.updated_at,
            latest_trail_point=latest_trail_point,
            trail_point_created=trail_point_created,
        )

    @staticmethod
    def _state_error(message: str) -> ApplicationError:
        return ApplicationError(ErrorCode.INVALID_EXPLORATION_STATE, message, status_code=409)

    @staticmethod
    def _conflict_error() -> ApplicationError:
        return ApplicationError(
            ErrorCode.EXPLORATION_CONFLICT,
            "The exploration session changed concurrently. Reload it and retry.",
            status_code=409,
        )
