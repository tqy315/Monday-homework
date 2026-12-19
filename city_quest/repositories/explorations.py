"""Persistence boundary for exploration session state and optimistic updates."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from city_quest.db.models.exploration import ExplorationSession


class ExplorationRepository:
    """Create and read sessions, and compare-and-set their mutable state."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        *,
        owner_id: str,
        city_id: str,
        itinerary_id: str | None = None,
        mode: str,
        status: str,
        current_position: dict | None,
        demo_start_location: dict | None,
        demo_move_step_m: float,
        commit: bool = True,
    ) -> ExplorationSession:
        row = ExplorationSession(
            id=str(uuid4()), owner_id=owner_id, city_id=city_id,
            itinerary_id=itinerary_id, mode=mode,
            status=status, current_position=current_position,
            demo_start_location=demo_start_location,
            demo_move_step_m=demo_move_step_m, state_revision=1,
        )
        self.session.add(row)
        if commit:
            self.session.commit()
            self.session.refresh(row)
        return row

    def get(self, session_id: str) -> ExplorationSession | None:
        return self.session.get(ExplorationSession, session_id)

    def compare_and_set(
        self,
        session_id: str,
        expected_revision: int,
        *,
        current_position: dict | None = None,
        update_position: bool = False,
        status: str | None = None,
        mode: str | None = None,
        demo_start_location: dict | None = None,
        update_demo_start_location: bool = False,
        commit: bool = True,
    ) -> ExplorationSession | None:
        """Update one session only if its caller observed the current revision."""
        values: dict = {
            "state_revision": expected_revision + 1,
            "updated_at": datetime.now(timezone.utc),
        }
        if update_position:
            values["current_position"] = current_position
        if status is not None:
            values["status"] = status
        if mode is not None:
            values["mode"] = mode
        if update_demo_start_location:
            values["demo_start_location"] = demo_start_location
        result = self.session.execute(
            update(ExplorationSession)
            .where(
                ExplorationSession.id == session_id,
                ExplorationSession.state_revision == expected_revision,
            )
            .values(**values)
        )
        if result.rowcount != 1:
            self.session.rollback()
            return None
        if commit:
            self.session.commit()
        row = self.session.get(ExplorationSession, session_id)
        if row is not None and commit:
            self.session.refresh(row)
        return row
