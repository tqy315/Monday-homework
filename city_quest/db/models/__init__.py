"""ORM models registered with the shared SQLAlchemy metadata."""

from city_quest.db.models.system_metadata import SystemMetadata
from city_quest.db.models.place import (
    DiscoverySessionState,
    Place,
    PlaceDiscovery,
    PlaceDiscoveryBatch,
    PlaceProviderIdentity,
)
from city_quest.db.models.itinerary import (
    Itinerary,
    ItineraryStop,
    ItineraryVersion,
    RouteSegment,
    Trip,
    UserConfirmation,
    UserPlaceSelection,
)
from city_quest.db.models.exploration import ExplorationSession, TrailPoint
from city_quest.db.models.arrival import ArrivalEvent

__all__ = [
    "SystemMetadata", "Place", "PlaceProviderIdentity",
    "PlaceDiscoveryBatch", "PlaceDiscovery", "DiscoverySessionState",
    "Trip", "Itinerary", "ItineraryVersion", "ItineraryStop", "RouteSegment", "UserConfirmation", "UserPlaceSelection",
    "ExplorationSession",
    "TrailPoint",
    "ArrivalEvent",
]
