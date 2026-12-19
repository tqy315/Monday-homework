"""Build the selected Places Provider without network activity at startup."""

from city_quest.core.config import Settings
from city_quest.providers.places.amap import AmapPlacesProvider
from city_quest.providers.places.base import PlacesProvider, UnconfiguredPlacesProvider


def build_places_provider(settings: Settings) -> PlacesProvider:
    """Return AMap only when selected; missing keys fail on call, not app startup."""
    if settings.places_provider == "amap":
        return AmapPlacesProvider(settings)
    return UnconfiguredPlacesProvider()
