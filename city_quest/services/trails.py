"""Shared Normal and Teacher Demo TrailPoint persistence and query service."""

from __future__ import annotations

from sqlalchemy.orm import Session

from city_quest.domain.exploration import PositionFix, TrailPointSnapshot
from city_quest.repositories.trails import TrailRepository


class TrailService:
    """Append position fixes within a caller's transaction and return pages."""

    def __init__(self, session: Session) -> None:
        self.repository = TrailRepository(session)

    def append_in_transaction(
        self,
        session_id: str,
        fix: PositionFix,
        *,
        is_discontinuity: bool,
    ) -> TrailPointSnapshot:
        row = self.repository.append(
            session_id, fix.model_dump(mode="json"), is_discontinuity=is_discontinuity,
        )
        return self._snapshot(row)

    def list(self, session_id: str, *, after_sequence: int = 0, limit: int = 200) -> list[TrailPointSnapshot]:
        rows = self.repository.list_after(session_id, after_sequence=after_sequence, limit=limit)
        return [self._snapshot(row) for row in rows]

    def latest(self, session_id: str) -> TrailPointSnapshot | None:
        row = self.repository.latest(session_id)
        return self._snapshot(row) if row else None

    def delete_session_points_in_transaction(self, session_id: str) -> int:
        """Delete one session's points; the caller owns commit and rollback."""
        return self.repository.delete_session_points(session_id)

    @staticmethod
    def _snapshot(row) -> TrailPointSnapshot:
        from city_quest.domain.coordinates import GeoPoint
        from city_quest.domain.exploration import PositionSource

        return TrailPointSnapshot(
            trail_point_id=row.id,
            exploration_session_id=row.exploration_session_id,
            sequence_number=row.sequence_number,
            point=GeoPoint(
                longitude=row.longitude, latitude=row.latitude,
                coordinate_system=row.coordinate_system,
            ),
            source=PositionSource(row.position_source),
            is_mock=row.is_mock,
            accuracy_m=row.accuracy_m,
            captured_at=row.captured_at,
            received_at=row.received_at,
            is_discontinuity=row.is_discontinuity,
        )
