"""Place creation, coordinate normalization, provider-ID mapping, and deduplication."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from geographiclib.geodesic import Geodesic
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from city_quest.core.errors import ApplicationError, ErrorCode
from city_quest.db.models.place import Place
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.domain.places import (
    PlaceData,
    PlaceRecord,
    normalize_place_address,
    normalize_place_name,
    similar_name,
)
from city_quest.repositories.places import PlaceRepository


class DuplicatePlaceError(ApplicationError):
    """A provider identity or strong same-place match already exists."""

    def __init__(self, existing_place_id: str) -> None:
        super().__init__(ErrorCode.DUPLICATE_PLACE, "A matching place already exists.", status_code=409)
        self.existing_place_id = existing_place_id


@dataclass(frozen=True)
class PlaceUpsertResult:
    """Place returned by an idempotent upsert and whether a row was created."""

    place: PlaceRecord
    created: bool
    duplicate_reason: str | None = None


class PlaceService:
    """Create canonical Place data while preserving coordinates and source provenance."""

    def __init__(
        self,
        session: Session,
        *,
        transformer: CoordinateTransformer | None = None,
        duplicate_distance_m: float = 30,
    ) -> None:
        self.session = session
        self.repository = PlaceRepository(session)
        self.transformer = transformer or CoordinateTransformer()
        self.duplicate_distance_m = duplicate_distance_m

    def get(self, place_id: str) -> PlaceRecord | None:
        row = self.repository.get(place_id)
        return self._to_record(row) if row else None

    def list_city(self, city_id: str) -> list[PlaceRecord]:
        return [self._to_record(row) for row in self.repository.list_city(city_id)]

    def upsert(self, data: PlaceData) -> PlaceUpsertResult:
        """Return an existing provider/semantic duplicate or persist one canonical place."""
        normalized_name = normalize_place_name(data.name)
        normalized_address = normalize_place_address(data.address)
        if data.provider_place_id:
            existing = self.repository.get_by_provider_id(data.provider_name, data.provider_place_id)
            if existing:
                return PlaceUpsertResult(self._to_record(existing), False, "provider_identity")

        canonical_coordinates = (
            self.transformer.convert(data.coordinates, CoordinateSystem.WGS84)
            if data.coordinates is not None else None
        )
        duplicate = self._find_semantic_duplicate(
            data,
            normalized_name,
            normalized_address,
            canonical_coordinates,
        )
        if duplicate:
            if data.provider_place_id and not duplicate.provider_place_id:
                duplicate.provider_name = data.provider_name
                duplicate.provider_place_id = data.provider_place_id
                duplicate.updated_at = datetime.now(timezone.utc)
                self.session.commit()
                self.session.refresh(duplicate)
            return PlaceUpsertResult(
                self._to_record(duplicate),
                False,
                "normalized_name_and_address" if normalized_address else "similar_name_and_distance",
            )

        now = datetime.now(timezone.utc)
        raw = data.coordinates
        row = Place(
            id=str(uuid4()),
            name=data.name,
            normalized_name=normalized_name,
            city_id=data.city_id,
            category=data.category.value,
            address=data.address,
            normalized_address=normalized_address,
            subcategory=data.subcategory,
            longitude=canonical_coordinates.longitude if canonical_coordinates else None,
            latitude=canonical_coordinates.latitude if canonical_coordinates else None,
            coordinate_system=CoordinateSystem.WGS84.value if canonical_coordinates else None,
            source_coordinate_system=raw.coordinate_system.value if raw else None,
            coordinate_transform_library=(self.transformer.LIBRARY_NAME if raw else None),
            coordinate_transform_version=(self.transformer.LIBRARY_VERSION if raw else None),
            provider_name=data.provider_name,
            provider_place_id=data.provider_place_id,
            source_name=data.source_name,
            source_url=data.source_url,
            source_type=data.source_type.value,
            verification_status=data.verification_status.value,
            last_verified_at=data.last_verified_at,
            geofence_radius_m=data.geofence_radius_m,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        try:
            self.repository.add(row)
            if data.provider_place_id:
                self.repository.add_provider_identity(
                    data.provider_name,
                    data.provider_place_id,
                    row.id,
                )
            self.session.commit()
            self.session.refresh(row)
        except IntegrityError:
            self.session.rollback()
            if data.provider_place_id:
                existing = self.repository.get_by_provider_id(data.provider_name, data.provider_place_id)
                if existing:
                    return PlaceUpsertResult(self._to_record(existing), False, "concurrent_provider_identity")
            raise
        return PlaceUpsertResult(self._to_record(row), True)

    def _find_semantic_duplicate(
        self,
        incoming: PlaceData,
        normalized_name: str,
        normalized_address: str | None,
        coordinates: GeoPoint | None,
    ) -> Place | None:
        for existing in self.repository.list_city(incoming.city_id):
            if existing.provider_name == incoming.provider_name and incoming.provider_place_id:
                if existing.provider_place_id == incoming.provider_place_id:
                    return existing
            if existing.normalized_name == normalized_name and normalized_address:
                if existing.normalized_address == normalized_address:
                    if incoming.provider_place_id:
                        self.repository.add_provider_identity(
                            incoming.provider_name,
                            incoming.provider_place_id,
                            existing.id,
                        )
                        self.session.commit()
                    return existing
            if coordinates and existing.latitude is not None and existing.longitude is not None:
                distance = Geodesic.WGS84.Inverse(
                    coordinates.latitude,
                    coordinates.longitude,
                    existing.latitude,
                    existing.longitude,
                )["s12"]
                if distance <= self.duplicate_distance_m and similar_name(existing.name, incoming.name):
                    if incoming.provider_place_id:
                        self.repository.add_provider_identity(
                            incoming.provider_name,
                            incoming.provider_place_id,
                            existing.id,
                        )
                        self.session.commit()
                    return existing
        return None

    def _to_record(self, row: Place) -> PlaceRecord:
        point = None
        if row.longitude is not None and row.latitude is not None and row.coordinate_system:
            point = GeoPoint(
                longitude=row.longitude,
                latitude=row.latitude,
                coordinate_system=CoordinateSystem(row.coordinate_system),
            )
        provider_identities = [
            {"provider_name": identity.provider_name, "provider_place_id": identity.provider_place_id}
            for identity in self.repository.list_provider_identities(row.id)
        ]
        if row.provider_place_id and not any(
            item["provider_name"] == row.provider_name and item["provider_place_id"] == row.provider_place_id
            for item in provider_identities
        ):
            provider_identities.append({"provider_name": row.provider_name, "provider_place_id": row.provider_place_id})
        return PlaceRecord(
            id=row.id,
            name=row.name,
            normalized_name=row.normalized_name,
            city_id=row.city_id,
            category=row.category,
            address=row.address,
            subcategory=row.subcategory,
            coordinates=point,
            provider_name=row.provider_name,
            provider_place_id=row.provider_place_id,
            provider_identities=provider_identities,
            source_name=row.source_name,
            source_url=row.source_url,
            source_type=row.source_type,
            verification_status=row.verification_status,
            last_verified_at=row.last_verified_at,
            geofence_radius_m=row.geofence_radius_m,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
