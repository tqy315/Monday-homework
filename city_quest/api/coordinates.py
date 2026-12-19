"""Coordinate conversion endpoint for browser map adapters."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint

router = APIRouter(prefix="/api/v1/coordinates", tags=["coordinates"])


class CoordinateConversionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    points: list[GeoPoint] = Field(min_length=1, max_length=500)
    target: CoordinateSystem


class CoordinateConversionResponse(BaseModel):
    points: list[GeoPoint]
    target: CoordinateSystem


@router.post("/convert", response_model=CoordinateConversionResponse)
def convert_coordinates(body: CoordinateConversionRequest) -> CoordinateConversionResponse:
    transformer = CoordinateTransformer()
    return CoordinateConversionResponse(
        points=[transformer.convert(point, body.target) for point in body.points],
        target=body.target,
    )
