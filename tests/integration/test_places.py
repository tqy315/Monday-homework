"""Place normalization, provider-ID mapping, dedupe, and Alembic persistence."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.catalog import PlaceSearchInput
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType, VerificationStatus
from city_quest.providers.contracts import NearbyPlacesResponse, PlaceResult
from city_quest.repositories.places import PlaceRepository
from city_quest.services.place_search import PlaceSearchService
from city_quest.services.places import PlaceService


def _place(**updates) -> PlaceData:
    values = {
        "name": "长沙测试文化馆",
        "city_id": "changsha",
        "category": PlaceCategory.CULTURAL_SITE,
        "address": "长沙市测试区示例路 1 号",
        "coordinates": GeoPoint(longitude=112.9388, latitude=28.2282, coordinate_system="GCJ02"),
        "provider_name": "test_provider",
        "provider_place_id": "provider-poi-1",
        "source_name": "test_provider",
        "source_url": "https://provider.invalid/place/provider-poi-1",
        "source_type": PlaceSourceType.DEMO,
        "verification_status": VerificationStatus.UNVERIFIED,
        "last_verified_at": datetime(2026, 12, 16, tzinfo=timezone.utc),
    }
    values.update(updates)
    return PlaceData.model_validate(values)


def test_place_upsert_persists_canonical_coordinates_provenance_and_timestamps(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        with Session(engine) as session:
            result = PlaceService(session).upsert(_place())
            assert result.created is True
            assert result.place.provider_place_id == "provider-poi-1"
            assert result.place.coordinates is not None
            assert result.place.coordinates.coordinate_system.value == "WGS84"
            assert result.place.verification_status == "unverified"
            place_id = result.place.id

        with Session(engine) as session:
            stored = PlaceRepository(session).get(place_id)
            assert stored is not None
            assert stored.source_coordinate_system == "GCJ02"
            assert stored.coordinate_transform_library == "coordtransform"
            assert stored.coordinate_transform_version == "0.2.1"
            assert stored.provider_place_id == "provider-poi-1"
            assert stored.source_url == "https://provider.invalid/place/provider-poi-1"
            assert stored.created_at is not None and stored.updated_at is not None
    finally:
        engine.dispose()


def test_provider_id_and_same_address_dedupe_map_new_provider_id_to_canonical_place(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        with Session(engine) as session:
            service = PlaceService(session)
            first = service.upsert(_place())
            repeated = service.upsert(_place(name="完全不同的供应商名称"))
            alias = service.upsert(_place(
                name=" 长沙测试文化馆 ",
                provider_name="second_provider",
                provider_place_id="second-provider-poi",
            ))

            assert repeated.created is False
            assert repeated.duplicate_reason == "provider_identity"
            assert alias.created is False
            assert alias.duplicate_reason == "normalized_name_and_address"
            assert alias.place.id == first.place.id
            assert {item.provider_place_id for item in alias.place.provider_identities} == {
                "provider-poi-1", "second-provider-poi",
            }
            session.rollback()
    finally:
        engine.dispose()


def test_same_name_in_a_different_city_or_far_away_location_is_not_merged(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        with Session(engine) as session:
            service = PlaceService(session)
            first = service.upsert(_place()).place
            other_city = service.upsert(_place(
                city_id="another-city",
                provider_name="other_provider",
                provider_place_id="other-city-id",
            ))
            far_away = service.upsert(_place(
                provider_name="remote_provider",
                provider_place_id="remote-id",
                address="长沙市另一地区远处",
                coordinates=GeoPoint(longitude=113.4, latitude=28.7, coordinate_system="GCJ02"),
            ))
            assert other_city.created and other_city.place.id != first.id
            assert far_away.created and far_away.place.id != first.id
            assert len(PlaceRepository(session).list_city("changsha")) == 2
            session.rollback()
    finally:
        engine.dispose()


def test_search_results_are_persisted_in_the_requested_canonical_city(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        with Session(engine) as session:
            service = PlaceSearchService(session, provider=None)
            response = service.persist_results(
                PlaceSearchInput(
                    keywords="测试景点",
                    city_id="trip-city-id",
                    city_name="测试城市",
                ),
                NearbyPlacesResponse(
                    provider_name="search-test",
                    source_type="provider",
                    is_mock=False,
                    places=[PlaceResult(
                        provider_place_id="trip-city-place",
                        name="测试城市规范地点",
                        category="风景名胜",
                        city_name="测试城市",
                        coordinates={
                            "longitude": 112.9388,
                            "latitude": 28.2282,
                            "coordinate_system": "WGS84",
                        },
                        source_name="search-test",
                        source_type="provider",
                        verification_status="verified",
                    )],
                ),
            )
            place = response.places[0].place
            assert place.city_id == "trip-city-id"
            assert place.id in {item.id for item in PlaceRepository(session).list_city("trip-city-id")}
            assert PlaceRepository(session).list_city("changsha") == []
    finally:
        engine.dispose()


def test_place_migration_schema_has_unique_provider_mapping_and_nullable_facts(migrated_database) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        inspector = inspect(engine)
        assert "places" in inspector.get_table_names()
        columns = {item["name"]: item for item in inspector.get_columns("places")}
        assert columns["latitude"]["nullable"]
        assert columns["longitude"]["nullable"]
        assert columns["coordinate_system"]["nullable"]
        assert {"provider_name", "provider_place_id"}.issubset(columns)
        indexes = inspector.get_indexes("places")
        assert any(
            item["name"] == "uq_places_provider_identity" and item["unique"]
            for item in indexes
        )
    finally:
        engine.dispose()
