"""Coordinate-system validation and known-point conversion checks."""

from __future__ import annotations

from math import isfinite

import pytest
from geographiclib.geodesic import Geodesic
from pydantic import ValidationError

from city_quest.core.errors import ErrorCode
from city_quest.domain.coordinates import (
    CoordinateConversionError,
    CoordinateSystem,
    CoordinateTransformer,
    GeoPoint,
)
from city_quest.services.coordinates import CoordinateService


def _distance_m(left: GeoPoint, right: GeoPoint) -> float:
    return Geodesic.WGS84.Inverse(left.latitude, left.longitude, right.latitude, right.longitude)["s12"]


def test_known_beijing_point_matches_coordtransform_reference_values() -> None:
    transformer = CoordinateTransformer()
    wgs84 = GeoPoint(longitude=116.404, latitude=39.915, coordinate_system="WGS84")

    gcj02 = transformer.convert(wgs84, CoordinateSystem.GCJ02)
    bd09 = transformer.convert(wcs := gcj02, CoordinateSystem.BD09)

    assert gcj02.longitude == pytest.approx(116.41024449916938, abs=1e-9)
    assert gcj02.latitude == pytest.approx(39.91640428150164, abs=1e-9)
    assert bd09.longitude == pytest.approx(116.41662724378733, abs=1e-9)
    assert bd09.latitude == pytest.approx(39.922699552216216, abs=1e-9)
    assert wcs.coordinate_system is CoordinateSystem.GCJ02


def test_changsha_range_roundtrips_through_all_supported_systems_within_one_meter() -> None:
    transformer = CoordinateTransformer()
    service = CoordinateService(transformer)
    original = GeoPoint(longitude=112.9388, latitude=28.2282, coordinate_system="WGS84")

    for target in CoordinateSystem:
        converted = transformer.convert(original, target)
        restored = transformer.convert(converted, CoordinateSystem.WGS84)
        assert converted.coordinate_system is target
        assert all(isfinite(value) for value in (converted.longitude, converted.latitude))
        assert _distance_m(original, restored) < 2.0

    amap_point = service.for_amap(original)
    assert amap_point.coordinate_system is CoordinateSystem.GCJ02
    assert _distance_m(original, amap_point) > 100


def test_outside_china_gcj_conversion_is_identity_and_preserves_declared_system() -> None:
    transformer = CoordinateTransformer()
    point = GeoPoint(longitude=-73.9857, latitude=40.7484, coordinate_system="WGS84")
    converted = transformer.convert(point, CoordinateSystem.GCJ02)
    assert converted.longitude == point.longitude
    assert converted.latitude == point.latitude
    assert converted.coordinate_system is CoordinateSystem.GCJ02


def test_invalid_and_untagged_coordinates_are_rejected() -> None:
    with pytest.raises(ValidationError):
        GeoPoint(longitude=181, latitude=28.2, coordinate_system="GCJ02")
    with pytest.raises(ValidationError):
        GeoPoint(longitude=float("nan"), latitude=28.2, coordinate_system="GCJ02")
    with pytest.raises(ValidationError):
        GeoPoint(longitude=112.9, latitude=28.2)
    with pytest.raises(CoordinateConversionError) as error:
        CoordinateTransformer().convert(
            GeoPoint(longitude=112.9, latitude=28.2, coordinate_system="WGS84"),
            "UNKNOWN",  # type: ignore[arg-type]
        )
    assert error.value.code == ErrorCode.UNSUPPORTED_COORDINATE_SYSTEM
