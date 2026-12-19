"""Database queries for Trips and immutable itinerary version snapshots."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from city_quest.db.models.itinerary import (
    Itinerary,
    ItineraryStop,
    ItineraryVersion,
    RouteSegment,
    Trip,
    UserConfirmation,
)


class ItineraryRepository:
    """Persistence operations without state-transition policy."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def trip(self, trip_id: str) -> Trip | None:
        return self.session.get(Trip, trip_id)

    def itinerary(self, itinerary_id: str) -> Itinerary | None:
        return self.session.get(Itinerary, itinerary_id)

    def owned_active_itinerary(self, itinerary_id: str, *, owner_id: str, city_id: str) -> Itinerary | None:
        return self.session.scalar(select(Itinerary).join(
            Trip, Trip.id == Itinerary.trip_id,
        ).where(
            Itinerary.id == itinerary_id,
            Itinerary.status == "active",
            Trip.owner_id == owner_id,
            Trip.city_id == city_id,
            Trip.status == "active",
        ))

    def version(self, itinerary_id: str, version_number: int) -> ItineraryVersion | None:
        return self.session.scalar(select(ItineraryVersion).where(
            ItineraryVersion.itinerary_id == itinerary_id,
            ItineraryVersion.version_number == version_number,
        ))

    def current_version(self, itinerary: Itinerary) -> ItineraryVersion:
        version = self.version(itinerary.id, itinerary.current_version_number)
        if version is None:
            raise RuntimeError("Itinerary current version pointer is broken")
        return version

    def candidate(self, itinerary_id: str) -> ItineraryVersion | None:
        return self.session.scalar(select(ItineraryVersion).where(
            ItineraryVersion.itinerary_id == itinerary_id,
            ItineraryVersion.status == "candidate",
        ))

    def stops(self, version_id: str) -> list[ItineraryStop]:
        return list(self.session.scalars(select(ItineraryStop).where(
            ItineraryStop.itinerary_version_id == version_id,
        ).order_by(ItineraryStop.sequence_number)))

    def route_segments(self, version_id: str) -> list[RouteSegment]:
        return list(self.session.scalars(select(RouteSegment).where(
            RouteSegment.itinerary_version_id == version_id,
        ).order_by(RouteSegment.sequence_number)))

    def history(self, itinerary_id: str) -> list[ItineraryVersion]:
        return list(self.session.scalars(select(ItineraryVersion).where(
            ItineraryVersion.itinerary_id == itinerary_id,
        ).order_by(ItineraryVersion.version_number)))

    def confirmations(self, itinerary_id: str) -> list[UserConfirmation]:
        return list(self.session.scalars(select(UserConfirmation).where(
            UserConfirmation.itinerary_id == itinerary_id,
        ).order_by(UserConfirmation.expected_revision, UserConfirmation.id)))
