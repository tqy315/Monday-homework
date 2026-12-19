"""Persistence for discovery batches, session trigger state, and user status."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from city_quest.db.models.place import DiscoverySessionState, PlaceDiscovery, PlaceDiscoveryBatch
from city_quest.domain.discovery import DiscoveryStatus


class DiscoveryRepository:
    """Repository methods for D3 discovery state, independent of an itinerary."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_session_state(self, exploration_id: str) -> DiscoverySessionState | None:
        return self.session.get(DiscoverySessionState, exploration_id)

    def save_session_state(self, state: DiscoverySessionState) -> DiscoverySessionState:
        self.session.add(state)
        self.session.flush()
        return state

    def reserve_attempt(self, exploration_id: str, *, now: datetime, cooldown_seconds: float) -> bool:
        """Atomically claim one provider attempt for this session/cooldown window."""
        self.session.execute(sqlite_insert(DiscoverySessionState).values(
            exploration_id=exploration_id,
            last_attempted_at=None,
        ).on_conflict_do_nothing(index_elements=["exploration_id"]))
        cutoff = now - timedelta(seconds=cooldown_seconds)
        result = self.session.execute(update(DiscoverySessionState).where(
            DiscoverySessionState.exploration_id == exploration_id,
            or_(
                DiscoverySessionState.last_attempted_at.is_(None),
                DiscoverySessionState.last_attempted_at <= cutoff,
            ),
        ).values(last_attempted_at=now, updated_at=now))
        self.session.commit()
        return result.rowcount == 1

    def get_discovery(self, exploration_id: str, place_id: str) -> PlaceDiscovery | None:
        return self.session.scalar(select(PlaceDiscovery).where(
            PlaceDiscovery.exploration_id == exploration_id,
            PlaceDiscovery.place_id == place_id,
        ))

    def list_discoveries(
        self,
        exploration_id: str,
        *,
        status: str | None = None,
        saved_only: bool = False,
    ) -> list[PlaceDiscovery]:
        query = select(PlaceDiscovery).where(PlaceDiscovery.exploration_id == exploration_id)
        if status is not None:
            query = query.where(PlaceDiscovery.status == status)
        if saved_only:
            query = query.where(PlaceDiscovery.is_saved.is_(True))
        return list(self.session.scalars(query.order_by(PlaceDiscovery.discovered_at, PlaceDiscovery.id)))

    def add_batch(self, batch: PlaceDiscoveryBatch) -> PlaceDiscoveryBatch:
        self.session.add(batch)
        self.session.flush()
        return batch

    def add_discovery(self, discovery: PlaceDiscovery) -> PlaceDiscovery:
        self.session.add(discovery)
        self.session.flush()
        return discovery

