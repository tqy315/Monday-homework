"""SQLAlchemy repository for canonical places and provider identity lookup."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from city_quest.db.models.place import Place, PlaceProviderIdentity


class PlaceRepository:
    """Data-access methods for Place, deliberately free of request policy."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, place_id: str) -> Place | None:
        return self.session.get(Place, place_id)

    def get_by_provider_id(self, provider_name: str, provider_place_id: str) -> Place | None:
        identity = self.session.get(PlaceProviderIdentity, (provider_name, provider_place_id))
        if identity:
            return self.session.get(Place, identity.place_id)
        return self.session.scalar(select(Place).where(
            Place.provider_name == provider_name,
            Place.provider_place_id == provider_place_id,
        ))

    def list_city(self, city_id: str) -> list[Place]:
        return list(self.session.scalars(
            select(Place).where(Place.city_id == city_id, Place.is_active.is_(True)).order_by(Place.name, Place.id)
        ))

    def add(self, place: Place) -> Place:
        self.session.add(place)
        self.session.flush()
        return place

    def add_provider_identity(self, provider_name: str, provider_place_id: str, place_id: str) -> None:
        self.session.add(PlaceProviderIdentity(
            provider_name=provider_name,
            provider_place_id=provider_place_id,
            place_id=place_id,
        ))
        self.session.flush()

    def list_provider_identities(self, place_id: str) -> list[PlaceProviderIdentity]:
        return list(self.session.scalars(select(PlaceProviderIdentity).where(
            PlaceProviderIdentity.place_id == place_id,
        ).order_by(PlaceProviderIdentity.provider_name, PlaceProviderIdentity.provider_place_id)))

