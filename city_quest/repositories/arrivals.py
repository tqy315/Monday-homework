"""Persistence queries for idempotent exploration arrival events."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from city_quest.db.models.arrival import ArrivalEvent


class ArrivalRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def for_session_place(self, session_id: str, place_id: str) -> ArrivalEvent | None:
        return self.session.scalar(select(ArrivalEvent).where(
            ArrivalEvent.exploration_session_id == session_id,
            ArrivalEvent.place_id == place_id,
        ))

    def list_for_session(self, session_id: str) -> list[ArrivalEvent]:
        return list(self.session.scalars(select(ArrivalEvent).where(
            ArrivalEvent.exploration_session_id == session_id,
        ).order_by(ArrivalEvent.occurred_at, ArrivalEvent.id)))

    def add(self, event: ArrivalEvent) -> None:
        self.session.add(event)
        self.session.flush()
