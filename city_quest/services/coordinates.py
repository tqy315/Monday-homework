"""Application service for explicit geographic coordinate normalization."""

from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint


class CoordinateService:
    """Expose conversion at service boundaries and canonical WGS84 storage."""

    def __init__(self, transformer: CoordinateTransformer | None = None) -> None:
        self.transformer = transformer or CoordinateTransformer()

    def to_canonical(self, point: GeoPoint) -> GeoPoint:
        """Normalize stored place coordinates to WGS84, preserving explicit tags."""
        return self.transformer.convert(point, CoordinateSystem.WGS84)

    def for_amap(self, point: GeoPoint) -> GeoPoint:
        """Convert provider request centers to AMap's domestic map coordinate system."""
        return self.transformer.convert(point, CoordinateSystem.GCJ02)
