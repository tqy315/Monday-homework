"""Session-scoped discovery reads and explicit saved-state changes."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy.orm import Session

from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.db.models.exploration import ExplorationSession
from city_quest.db.models.place import Place, PlaceDiscovery, PlaceDiscoveryBatch
from city_quest.domain.catalog import ExplorationDiscoveryItem
from city_quest.domain.discovery import DiscoveryStatus
from city_quest.repositories.discovery import DiscoveryRepository
from city_quest.repositories.explorations import ExplorationRepository
from city_quest.services.places import PlaceService


class ExplorationCatalogService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.discoveries = DiscoveryRepository(session)
        self.explorations = ExplorationRepository(session)
        self.places = PlaceService(session)

    def list(
        self,
        exploration_id: str,
        *,
        status: DiscoveryStatus | None = None,
        saved_only: bool = False,
    ) -> list[ExplorationDiscoveryItem]:
        self._require_exploration(exploration_id)
        result = []
        for discovery in self.discoveries.list_discoveries(
            exploration_id,
            status=status.value if status else None,
            saved_only=saved_only,
        ):
            place = self.places.get(discovery.place_id)
            if place is None:
                continue
            result.append(ExplorationDiscoveryItem(
                exploration_id=exploration_id,
                place=place,
                status=DiscoveryStatus(discovery.status),
                discovered_at=discovery.discovered_at,
                discovery_source=discovery.discovery_source,
                is_mock=bool(self.session.get(PlaceDiscoveryBatch, discovery.discovery_batch_id).is_mock),
                is_saved=discovery.is_saved,
            ))
        return result

    def set_saved(self, exploration_id: str, place_id: str, saved: bool) -> ExplorationDiscoveryItem:
        exploration = self._require_exploration(exploration_id)
        row = self.discoveries.get_discovery(exploration_id, place_id)
        if row is None:
            if not saved:
                raise ApplicationError(ErrorCode.NO_RESULTS, "The place is not saved in this exploration.", status_code=404)
            row = self.ensure_discovered_place(exploration_id, place_id)
            row.is_saved = True
            self.session.commit()
            self.session.refresh(row)
        else:
            row.is_saved = saved
            self.session.commit()
            self.session.refresh(row)
        place = self.places.get(place_id)
        if place is None:
            raise ApplicationError(ErrorCode.NO_RESULTS, "The discovered place no longer exists.", status_code=404)
        return ExplorationDiscoveryItem(
            exploration_id=exploration_id,
            place=place,
            status=DiscoveryStatus(row.status),
            discovered_at=row.discovered_at,
            discovery_source=row.discovery_source,
            is_mock=bool(self.session.get(PlaceDiscoveryBatch, row.discovery_batch_id).is_mock),
            is_saved=row.is_saved,
        )

    def ensure_discovered_place(self, exploration_id: str, place_id: str) -> PlaceDiscovery:
        """Create a search-result discovery when a valid Place enters this exploration."""
        exploration = self._require_exploration(exploration_id)
        row = self.discoveries.get_discovery(exploration_id, place_id)
        if row is not None:
            return row
        place_row = self.session.get(Place, place_id)
        if place_row is None or not place_row.is_active:
            raise ApplicationError(ErrorCode.NO_RESULTS, "The place does not exist.", status_code=404)
        if _canonical_city_id(place_row.city_id) != _canonical_city_id(exploration.city_id):
            raise ApplicationError(ErrorCode.NO_RESULTS, "The place is outside this exploration city.", status_code=422)
        point = self._place_point(exploration, place_row)
        now = datetime.now(timezone.utc)
        batch = PlaceDiscoveryBatch(
            id=str(uuid4()), exploration_id=exploration_id,
            center_longitude=point["longitude"], center_latitude=point["latitude"],
            coordinate_system=point["coordinate_system"], search_radius_m=0,
            provider_name=place_row.provider_name, position_source="search_result",
            is_mock=place_row.source_type == "demo", searched_at=now,
        )
        self.session.add(batch)
        self.session.flush()
        row = PlaceDiscovery(
            id=str(uuid4()), exploration_id=exploration_id,
            discovery_batch_id=batch.id, place_id=place_id,
            discovered_at=now, discovery_longitude=point["longitude"],
            discovery_latitude=point["latitude"], coordinate_system=point["coordinate_system"],
            search_radius_m=0, discovery_source="search_result", status="discovered",
            is_saved=False,
        )
        self.session.add(row)
        self.session.flush()
        return row
    @staticmethod
    def _place_point(exploration: ExplorationSession, place: Place) -> dict[str, object]:
        if place.longitude is not None and place.latitude is not None and place.coordinate_system:
            return {
                "longitude": place.longitude,
                "latitude": place.latitude,
                "coordinate_system": place.coordinate_system,
            }
        current = exploration.current_position or exploration.demo_start_location
        if isinstance(current, dict) and {"longitude", "latitude", "coordinate_system"}.issubset(current):
            return {
                "longitude": current["longitude"],
                "latitude": current["latitude"],
                "coordinate_system": current["coordinate_system"],
            }
        raise ApplicationError(
            ErrorCode.NO_RESULTS,
            "The place has no usable coordinates for this exploration.",
            status_code=422,
        )

    def _require_exploration(self, exploration_id: str) -> ExplorationSession:
        row = self.explorations.get(exploration_id)
        if row is None:
            raise ApplicationError(
                ErrorCode.EXPLORATION_NOT_FOUND,
                "The exploration session does not exist.",
                status_code=404,
            )
        return row


def _canonical_city_id(value: str) -> str:
    normalized = value.strip().casefold()
    if normalized in {"changsha", "长沙"}:
        return "changsha"
    return normalized
