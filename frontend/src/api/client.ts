import type {
  Arrival,
  DailyPlan,
  Discovery,
  Exploration,
  Itinerary,
  Place,
  RouteSegment,
  TrailPoint,
  TripPlanningRequest,
  WorkflowResult,
} from "./types";

const baseUrl = (
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

export class ApiError extends Error {
  code: string;
  status: number;

  constructor(message: string, code: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

async function request<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = 20000,
): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${baseUrl}${path}`, {
      ...init,
      signal: init?.signal || controller.signal,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const error = payload?.error || {};
      throw new ApiError(
        error.message || payload?.detail || `请求失败（${response.status}）`,
        error.code || "http_error",
        response.status,
      );
    }
    return payload as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === "AbortError")
      throw new ApiError("请求超时，请稍后重试。", "timeout", 0);
    if (error instanceof TypeError)
      throw new ApiError(
        "网络请求未能完成，请检查服务连接或浏览器跨域配置。",
        "network_error",
        0,
      );
    throw new ApiError("请求未完成，请稍后重试。", "request_error", 0);
  } finally {
    window.clearTimeout(timeout);
  }
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  body: JSON.stringify(body),
});
const explorationPath = (id: string) =>
  `/api/v1/explorations/${encodeURIComponent(id)}`;

export const api = {
  health: () => request<{ status: string }>("/health/ready"),
  convertCoordinates: (
    points: Coordinates[],
    target: Coordinates["coordinate_system"],
  ) =>
    request<{ points: Coordinates[]; target: string }>(
      "/api/v1/coordinates/convert",
      json({ points, target }),
    ),
  searchPlaces: (keywords: string, city = "长沙", limit = 20, cityId = "changsha") =>
    request<{
      provider_name: string;
      is_mock: boolean;
      places: { place: Place; is_mock: boolean }[];
    }>(
      "/api/v1/places/search",
      json({ keywords, city_id: cityId, city_name: city, limit }),
    ),
  listPlaces: (city = "changsha") =>
    request<Place[]>(`/api/v1/places?city_id=${encodeURIComponent(city)}`),
  place: (id: string) =>
    request<Place>(`/api/v1/places/${encodeURIComponent(id)}`),
  createExploration: (
    mode: "normal" | "teacher_demo",
    itineraryId?: string,
    start?: Coordinates,
  ) =>
    request<Exploration>(
      "/api/v1/explorations",
      json({
        owner_id: "local-explorer",
        city_id: "changsha",
        mode,
        itinerary_id: itineraryId || null,
        demo_start_location: start || null,
      }),
    ),
  exploration: (id: string) => request<Exploration>(explorationPath(id)),
  updatePosition: (
    id: string,
    point: Coordinates,
    accuracy: number,
    capturedAt: string,
    revision: number,
  ) =>
    request<Exploration>(
      `${explorationPath(id)}/position`,
      json({
        point,
        accuracy_m: accuracy,
        captured_at: capturedAt,
        expected_revision: revision,
      }),
    ),
  demoMove: (id: string, direction: string, revision: number) =>
    request<Exploration>(
      `${explorationPath(id)}/demo/move`,
      json({ direction, expected_revision: revision }),
    ),
  demoAction: (
    id: string,
    action: "pause" | "resume" | "reset",
    revision: number,
  ) =>
    request<Exploration>(
      `${explorationPath(id)}/demo/${action}`,
      json({ expected_revision: revision }),
    ),
  demoTeleport: (id: string, target: Coordinates, revision: number) =>
    request<Exploration>(
      `${explorationPath(id)}/demo/teleport`,
      json({ target, expected_revision: revision }),
    ),
  demoArrival: (id: string, placeId: string, revision: number) =>
    request<Record<string, unknown>>(
      `${explorationPath(id)}/demo/arrival-trigger`,
      json({ place_id: placeId, expected_revision: revision }),
    ),
  trail: (id: string) =>
    request<TrailPoint[]>(`${explorationPath(id)}/trail?limit=500`),
  clearTrail: (id: string) =>
    request<{ session_id: string; deleted_count: number }>(
      `${explorationPath(id)}/trail`,
      { method: "DELETE" },
    ),
  arrivals: (id: string) =>
    request<Arrival[]>(`${explorationPath(id)}/arrivals`),
  discoveries: (id: string, status?: "saved") =>
    request<Discovery[]>(`${explorationPath(id)}/discoveries${status ? `?status=${status}` : ""}`),
  saveDiscovery: (sessionId: string, placeId: string, saved: boolean) =>
    request<Discovery>(
      `${explorationPath(sessionId)}/discoveries/${encodeURIComponent(placeId)}/saved`,
      { method: "PATCH", body: JSON.stringify({ saved }) },
    ),
  createItinerary: (
    title: string,
    placeIds: string[],
    explorationId?: string,
  ) =>
    request<Itinerary>(
      "/api/v1/itineraries",
      json({
        owner_id: "local-explorer",
        city_id: "changsha",
        title,
        selected_place_ids: placeIds,
        travel_mode: "walking",
        exploration_id: explorationId || null,
      }),
    ),
  createAITripPlan: (input: TripPlanningRequest) =>
    request<WorkflowResult>("/api/v1/itineraries/ai-plan", json(input), 200000),
  createAIItineraryRevision: (
    id: string,
    expectedRevision: number,
    baseVersionNumber: number,
    instruction: string,
    explorationId?: string,
  ) =>
    request<WorkflowResult>(
      `/api/v1/itineraries/${encodeURIComponent(id)}/revisions/ai`,
      json({
        actor_id: "local-explorer",
        expected_revision: expectedRevision,
        base_version_number: baseVersionNumber,
        instruction,
        exploration_id: explorationId || null,
      }),
      200000,
    ),
  createManualItineraryRevision: (
    id: string,
    expectedRevision: number,
    baseVersionNumber: number,
    days: (Pick<DailyPlan, "date" | "theme" | "overview" | "notes"> & {
      stops: Omit<DailyPlan["stops"][number], "schedule_is_suggestion">[];
    })[],
    explorationId?: string,
    visitedPlaceIds: string[] = [],
  ) =>
    request<WorkflowResult>(
      `/api/v1/itineraries/${encodeURIComponent(id)}/revisions/manual`,
      json({
        actor_id: "local-explorer",
        expected_revision: expectedRevision,
        base_version_number: baseVersionNumber,
        exploration_id: explorationId || null,
        days,
        visited_place_ids: visitedPlaceIds,
      }),
      200000,
    ),
  itinerary: (id: string) =>
    request<Itinerary>(`/api/v1/itineraries/${encodeURIComponent(id)}`),
  itineraryHistory: (id: string) =>
    request<Itinerary[]>(
      `/api/v1/itineraries/${encodeURIComponent(id)}/history`,
    ),
  proposePlace: (
    itineraryId: string,
    placeId: string,
    revision: number,
    explorationId?: string,
  ) =>
    request<WorkflowResult>(
      `/api/v1/itineraries/${encodeURIComponent(itineraryId)}/places/${encodeURIComponent(placeId)}/proposal`,
      json({
        actor_id: "local-explorer",
        expected_revision: revision,
        exploration_id: explorationId || null,
      }),
      200000,
    ),
  confirmItinerary: (
    id: string,
    action: "accept" | "reject",
    revision: number,
  ) =>
    request<Itinerary>(
      `/api/v1/itineraries/${encodeURIComponent(id)}/${action}`,
      json({ actor_id: "local-explorer", expected_revision: revision }),
    ),
  archiveItinerary: (id: string, revision: number) =>
    request<Itinerary>(
      `/api/v1/itineraries/${encodeURIComponent(id)}/archive`,
      json({ actor_id: "local-explorer", expected_revision: revision }),
    ),
};

export type Coordinates = {
  longitude: number;
  latitude: number;
  coordinate_system: "WGS84" | "GCJ02" | "BD09";
};
export { baseUrl };
