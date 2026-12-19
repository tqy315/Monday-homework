import type { Coordinates, Discovery, Place } from "../api/types";

const EARTH_RADIUS_M = 6_371_000;

function distanceMeters(left: Coordinates | null | undefined, right: Coordinates | null | undefined): number {
  if (!left || !right) return Number.POSITIVE_INFINITY;
  const latitudeDelta = ((right.latitude - left.latitude) * Math.PI) / 180;
  const longitudeDelta = ((right.longitude - left.longitude) * Math.PI) / 180;
  const leftLatitude = (left.latitude * Math.PI) / 180;
  const rightLatitude = (right.latitude * Math.PI) / 180;
  const value =
    Math.sin(latitudeDelta / 2) ** 2 +
    Math.cos(leftLatitude) * Math.cos(rightLatitude) * Math.sin(longitudeDelta / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(Math.min(1, value)));
}

function qualityRank(place: Place): number {
  if (place.verification_status === "verified") return 0;
  if (place.verification_status === "partially_verified") return 1;
  return 2;
}

export function selectNearbyDiscoveries(
  discoveries: Discovery[],
  current: Coordinates | null | undefined,
  limit = 5,
): Discovery[] {
  const unique = new Map<string, Discovery>();
  for (const item of discoveries) {
    const previous = unique.get(item.place.id);
    if (!previous || qualityRank(item.place) < qualityRank(previous.place)) {
      unique.set(item.place.id, item);
    }
  }
  return [...unique.values()]
    .sort((left, right) => {
      const distanceDifference =
        distanceMeters(left.place.coordinates, current) -
        distanceMeters(right.place.coordinates, current);
      if (distanceDifference !== 0) return distanceDifference;
      const qualityDifference = qualityRank(left.place) - qualityRank(right.place);
      if (qualityDifference !== 0) return qualityDifference;
      return left.place.name.localeCompare(right.place.name, "zh-CN");
    })
    .slice(0, Math.max(0, limit));
}

export function uniquePlaces(places: Place[]): Place[] {
  return [...new Map(places.map((place) => [place.id, place])).values()];
}
