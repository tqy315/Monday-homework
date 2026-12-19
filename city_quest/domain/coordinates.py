"""Coordinate systems and conversion through the pinned coordTransform library."""

from __future__ import annotations

import math
from enum import StrEnum

import coordTransform
from pydantic import BaseModel, ConfigDict, Field, model_validator

from city_quest.core.errors import ApplicationError, ErrorCode


class CoordinateSystem(StrEnum):
    """Supported geographic coordinate reference systems."""

    WGS84 = "WGS84"
    GCJ02 = "GCJ02"
    BD09 = "BD09"


class GeoPoint(BaseModel):
    """Longitude/latitude pair whose coordinate reference system is mandatory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)
    coordinate_system: CoordinateSystem

    @model_validator(mode="after")
    def coordinates_must_be_finite(self) -> "GeoPoint":
        if not math.isfinite(self.longitude) or not math.isfinite(self.latitude):
            raise ValueError("coordinates must be finite numbers")
        return self


class CoordinateConversionError(ApplicationError):
    """Invalid coordinate input or unsupported conversion request."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(code, message, status_code=422, retryable=False)


class CoordinateTransformer:
    """Convert WGS84, GCJ02, and BD09 using pinned coordTransform algorithms.

    The library applies the standard GCJ-02 transform and BD-09 transform. Its
    inverse GCJ-02 conversion is approximate, so the tested service contract
    bounds WGS84 round-trip error to two meters for the tested Changsha domain.
    """

    LIBRARY_NAME = "coordtransform"
    LIBRARY_VERSION = "0.2.1"

    def convert(self, point: GeoPoint, target: CoordinateSystem) -> GeoPoint:
        """Return a new point in the requested system without mutating input."""
        try:
            source = CoordinateSystem(point.coordinate_system)
            destination = CoordinateSystem(target)
        except ValueError as error:
            raise CoordinateConversionError(
                ErrorCode.UNSUPPORTED_COORDINATE_SYSTEM,
                "The requested coordinate system is not supported.",
            ) from error
        if source == destination:
            return point.model_copy(update={"coordinate_system": destination})

        transforms = {
            (CoordinateSystem.WGS84, CoordinateSystem.GCJ02): coordTransform.wgs84_to_gcj02,
            (CoordinateSystem.GCJ02, CoordinateSystem.WGS84): coordTransform.gcj02_to_wgs84,
            (CoordinateSystem.GCJ02, CoordinateSystem.BD09): coordTransform.gcj02_to_bd09,
            (CoordinateSystem.BD09, CoordinateSystem.GCJ02): coordTransform.bd09_to_gcj02,
            (CoordinateSystem.WGS84, CoordinateSystem.BD09): coordTransform.wgs84_to_bd09,
            (CoordinateSystem.BD09, CoordinateSystem.WGS84): coordTransform.bd09_to_wgs84,
        }
        transform = transforms.get((source, destination))
        if transform is None:
            raise CoordinateConversionError(
                ErrorCode.UNSUPPORTED_COORDINATE_SYSTEM,
                f"Conversion from {source.value} to {destination.value} is unavailable.",
            )
        try:
            longitude, latitude = transform(point.longitude, point.latitude)
            return GeoPoint(
                longitude=float(longitude),
                latitude=float(latitude),
                coordinate_system=destination,
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise CoordinateConversionError(
                ErrorCode.INVALID_COORDINATES,
                "Coordinate conversion failed for the supplied point.",
            ) from error
