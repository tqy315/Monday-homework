"""Repository queries and inserts for ordered exploration TrailPoints."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from city_quest.db.models.exploration import TrailPoint


class TrailRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def latest(self, session_id: str) -> TrailPoint | None:
        return self.session.scalar(select(TrailPoint).where(
            TrailPoint.exploration_session_id == session_id,
        ).order_by(TrailPoint.sequence_number.desc()).limit(1))

    def list_after(self, session_id: str, *, after_sequence: int, limit: int) -> list[TrailPoint]:
        return list(self.session.scalars(select(TrailPoint).where(
            TrailPoint.exploration_session_id == session_id,
            TrailPoint.sequence_number > after_sequence,
        ).order_by(TrailPoint.sequence_number).limit(limit)))

    def append(self, session_id: str, position: dict, *, is_discontinuity: bool) -> TrailPoint:
        last_sequence = self.session.scalar(select(func.max(TrailPoint.sequence_number)).where(
            TrailPoint.exploration_session_id == session_id,
        )) or 0
        point = position["point"]
        row = TrailPoint(
            id=str(uuid4()), exploration_session_id=session_id,
            sequence_number=last_sequence + 1,
            longitude=point["longitude"], latitude=point["latitude"],
            coordinate_system=point["coordinate_system"],
            position_source=position["source"], is_mock=position["is_mock"],
            accuracy_m=position.get("accuracy_m"),
            captured_at=self._datetime(position["captured_at"]),
            received_at=self._datetime(position["received_at"]),
            is_discontinuity=is_discontinuity,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def delete_session_points(self, session_id: str) -> int:
        """Delete only TrailPoints belonging to one validated exploration session."""
        result = self.session.execute(
            delete(TrailPoint).where(TrailPoint.exploration_session_id == session_id)
        )
        return max(0, result.rowcount or 0)

    @staticmethod
    def _datetime(value: datetime | str) -> datetime:
        return datetime.fromisoformat(value) if isinstance(value, str) else value
