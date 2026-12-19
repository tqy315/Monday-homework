export type Coordinates = {
  longitude: number;
  latitude: number;
  coordinate_system: "WGS84" | "GCJ02" | "BD09";
};

export type Place = {
  id: string;
  name: string;
  city_id: string;
  category: string;
  address?: string | null;
  subcategory?: string | null;
  coordinates?: Coordinates | null;
  provider_name: string;
  provider_place_id?: string | null;
  source_name: string;
  source_url?: string | null;
  source_type: string;
  verification_status: string;
  geofence_radius_m: number;
  created_at: string;
  updated_at: string;
};

export type Discovery = {
  exploration_id: string;
  place: Place;
  status: "discovered" | "viewed" | "selected" | "dismissed";
  is_saved: boolean;
  discovered_at: string;
  discovery_source: string;
  is_mock: boolean;
};

export type PositionFix = {
  point: Coordinates;
  source: string;
  accuracy_m?: number | null;
  captured_at: string;
  received_at: string;
  is_mock: boolean;
};

export type Exploration = {
  session_id: string;
  owner_id: string;
  city_id: string;
  itinerary_id?: string | null;
  mode: "normal" | "teacher_demo";
  status: string;
  current_position?: PositionFix | null;
  demo_start_location?: Coordinates | null;
  demo_move_step_m: number;
  state_revision: number;
  latest_trail_point?: TrailPoint | null;
  discovery_summary?: {
    attempted: boolean;
    triggered: boolean;
    reason: string;
    candidates: { place_id: string; name: string; is_mock: boolean }[];
    error_code?: string | null;
  } | null;
  arrival_summary?: Record<string, unknown> | null;
};

export type TrailPoint = {
  trail_point_id: string;
  exploration_session_id: string;
  sequence_number: number;
  point: Coordinates;
  source: string;
  is_mock: boolean;
  accuracy_m?: number | null;
  captured_at: string;
  received_at: string;
  is_discontinuity: boolean;
};

export type Arrival = {
  id: string;
  exploration_session_id: string;
  place_id: string;
  source: string;
  occurred_at: string;
  distance_m?: number | null;
  [key: string]: unknown;
};

export type ItineraryStop = {
  place_id: string;
  place_name: string;
  status: string;
  is_locked: boolean;
  original_user_selection: boolean;
  selection_source: string;
  arrival_time_estimate?: string | null;
  visit_duration_estimate_min?: number | null;
  route_distance_from_previous_m?: number | null;
  route_duration_from_previous_min?: number | null;
};

export type RouteSegment = {
  sequence_number: number;
  from_place_id: string;
  to_place_id: string;
  distance_m?: number | null;
  duration_s?: number | null;
  geometry: Coordinates[] | null;
  coordinate_system: string | null;
  provider_name?: string;
  is_mock?: boolean;
  route_status?: "completed" | "upcoming";
};

export type Itinerary = {
  itinerary_id: string;
  trip_id: string;
  title?: string;
  itinerary_version_id: string;
  version_number: number;
  based_on_version_number?: number | null;
  status: string;
  itinerary_status: string;
  state_revision: number;
  created_reason?: string;
  stops: ItineraryStop[];
  route_segments: RouteSegment[];
  daily_plan?: DailyPlan[];
  planning_request?: TripPlanningRequest | null;
  [key: string]: unknown;
};

export type DailyPlan = {
  date: string;
  theme: string;
  overview: string;
  stops: {
    place_id: string;
    arrival_time: string;
    visit_duration_min: number;
    notes: string;
    schedule_is_suggestion: boolean;
  }[];
  notes: string;
  route_support: "provider_walking" | "unsupported_transport" | "no_interplace_route";
  route_distance_m?: number | null;
  route_duration_s?: number | null;
  route_provider_names?: string[];
  is_mock: boolean;
};

export type TripPlanningRequest = {
  owner_id: string;
  destination: string;
  destination_city_id: string;
  start_date: string;
  end_date: string;
  travelers: number;
  interests: string[];
  pace: "relaxed" | "moderate" | "packed";
  travel_preference: "walking" | "public_transport" | "driving" | "mixed";
  must_visit: string[];
  excluded_types: string[];
  special_requirements: string;
  title?: string | null;
};

export type WorkflowResult = {
  workflow: {
    orchestrator?: string;
    route_agent?: string;
    critic?: string;
    status?: string;
    task_id?: string;
    is_mock?: boolean;
    tool_invocations?: Record<string, unknown>[];
    loop_status?: string;
    terminal_reason?: string | null;
    loop_trace?: AgentLoopTrace | null;
    agent_invocations?: AgentInvocation[];
    critic_findings?: string[];
    [key: string]: unknown;
  };
  current?: Itinerary | null;
  candidate?: Itinerary | null;
  change?: Record<string, unknown>;
};

export type AgentInvocation = {
  agent_name: string;
  status: string;
  provider_name: string;
  model_name?: string | null;
  duration_ms: number;
  is_mock?: boolean;
  error_code?: string | null;
};

export type AgentLoopTraceEvent = {
  event_id: string;
  iteration: number;
  event_type: string;
  actor: string;
  timestamp: string;
  status: string;
  summary: string;
  tool_name?: string | null;
  agent_name?: string | null;
  error_code?: string | null;
};

export type AgentLoopTrace = {
  loop_id: string;
  task_id: string;
  status: string;
  current_iteration: number;
  max_iterations: number;
  terminal_reason?: string | null;
  execution_results: Record<string, unknown>[];
  critic_findings: string[];
  tool_call_records: Record<string, unknown>[];
  agent_invocation_records: AgentInvocation[];
  events: AgentLoopTraceEvent[];
  final_result?: Record<string, unknown> | null;
};
