import type { Itinerary, WorkflowResult } from "../api/types";

export const WORKFLOW_SNAPSHOT_KEY = "cq.workflow.latest.v1";
const SNAPSHOT_VERSION = 1;
const MAX_SNAPSHOT_CHARS = 96_000;

export type WorkflowSnapshotSource = "live" | "restored";

export type WorkflowSnapshot = {
  snapshot_version: number;
  saved_at: string;
  workflow_type: string;
  request_summary: string;
  itinerary_id?: string;
  candidate_version_number?: number;
  candidate_status?: string;
  workflow: WorkflowResult["workflow"];
  change?: Record<string, unknown>;
};

export type WorkflowSnapshotLoad = {
  snapshot: WorkflowSnapshot | null;
  error: boolean;
};

export function saveLatestWorkflow(workflow: WorkflowResult): void {
  const serialized = JSON.stringify(toSnapshot(workflow));
  if (serialized.length > MAX_SNAPSHOT_CHARS) {
    throw new Error("Workflow display snapshot exceeds the local storage limit.");
  }
  window.localStorage.setItem(WORKFLOW_SNAPSHOT_KEY, serialized);
}

export function loadLatestWorkflow(): WorkflowSnapshotLoad {
  try {
    const value = window.localStorage.getItem(WORKFLOW_SNAPSHOT_KEY);
    if (!value) return { snapshot: null, error: false };
    const parsed: unknown = JSON.parse(value);
    if (!isWorkflowSnapshot(parsed)) {
      window.localStorage.removeItem(WORKFLOW_SNAPSHOT_KEY);
      return { snapshot: null, error: true };
    }
    return { snapshot: parsed, error: false };
  } catch {
    try {
      window.localStorage.removeItem(WORKFLOW_SNAPSHOT_KEY);
    } catch {
      // Storage may be disabled. The application can still run without a snapshot.
    }
    return { snapshot: null, error: true };
  }
}

export function clearLatestWorkflow(): void {
  window.localStorage.removeItem(WORKFLOW_SNAPSHOT_KEY);
}

export function hydrateWorkflowSnapshot(snapshot: WorkflowSnapshot): WorkflowResult {
  return {
    workflow: {
      ...snapshot.workflow,
      restored_from_snapshot: true,
      snapshot_saved_at: snapshot.saved_at,
      snapshot_workflow_type: snapshot.workflow_type,
      snapshot_request_summary: snapshot.request_summary,
      snapshot_itinerary_id: snapshot.itinerary_id,
      snapshot_candidate_version_number: snapshot.candidate_version_number,
      candidate_status: snapshot.candidate_status,
      candidate_status_refreshed: false,
    },
    current: null,
    candidate: null,
    change: snapshot.change || {},
  };
}

export function refreshRestoredCandidateStatus(
  result: WorkflowResult,
  current: Itinerary,
  history: Itinerary[],
): WorkflowResult {
  if (!result.workflow.restored_from_snapshot) return result;
  const itineraryId = result.workflow.snapshot_itinerary_id;
  const candidateVersion = result.workflow.snapshot_candidate_version_number;
  if (typeof itineraryId !== "string" || itineraryId !== current.itinerary_id) return result;
  const version = typeof candidateVersion === "number"
    ? history.find((item) => item.version_number === candidateVersion)
    : undefined;
  return {
    ...result,
    workflow: {
      ...result.workflow,
      candidate_status: typeof candidateVersion !== "number" ? "none" : version?.status || "unavailable",
      candidate_status_refreshed: true,
    },
  };
}

function toSnapshot(result: WorkflowResult): WorkflowSnapshot {
  const source = result.workflow;
  const loop = source.loop_trace;
  const candidate = result.candidate;
  return {
    snapshot_version: SNAPSHOT_VERSION,
    saved_at: new Date().toISOString(),
    workflow_type: shortText(source.orchestrator || "workflow", 80),
    request_summary: requestSummary(result),
    itinerary_id: candidate?.itinerary_id || result.current?.itinerary_id,
    candidate_version_number: candidate?.version_number,
    candidate_status: candidate?.status,
    workflow: {
      orchestrator: source.orchestrator,
      route_agent: source.route_agent,
      critic: source.critic,
      status: source.status,
      task_id: source.task_id,
      is_mock: source.is_mock,
      loop_status: source.loop_status,
      terminal_reason: source.terminal_reason,
      critic_findings: boundedStrings(source.critic_findings, 20),
      agent_invocations: (source.agent_invocations || []).slice(0, 40).map((item) => ({
        agent_name: shortText(item.agent_name, 100),
        status: shortText(item.status, 30),
        provider_name: shortText(item.provider_name, 100),
        model_name: item.model_name ? shortText(item.model_name, 100) : null,
        duration_ms: item.duration_ms,
        is_mock: item.is_mock,
        error_code: item.error_code ? shortText(item.error_code, 100) : null,
      })),
      tool_invocations: safeToolRecords(source.tool_invocations),
      loop_trace: loop ? {
        loop_id: shortText(loop.loop_id, 100),
        task_id: shortText(loop.task_id, 100),
        status: shortText(loop.status, 30),
        current_iteration: loop.current_iteration,
        max_iterations: loop.max_iterations,
        terminal_reason: loop.terminal_reason,
        critic_findings: boundedStrings(loop.critic_findings, 20),
        events: loop.events.slice(-128).map((event) => ({
          event_id: shortText(event.event_id, 100),
          iteration: event.iteration,
          event_type: shortText(event.event_type, 60),
          actor: shortText(event.actor, 100),
          timestamp: event.timestamp,
          status: shortText(event.status, 30),
          summary: shortText(event.summary, 500),
          tool_name: event.tool_name ? shortText(event.tool_name, 100) : null,
          agent_name: event.agent_name ? shortText(event.agent_name, 100) : null,
          error_code: event.error_code ? shortText(event.error_code, 100) : null,
        })),
        execution_results: loop.execution_results.slice(-64).map((item) => ({
          iteration: Number(item.iteration || 0),
          actor: shortText(item.actor, 100),
          action: shortText(item.action, 40),
          tool_name: typeof item.tool_name === "string" ? shortText(item.tool_name, 100) : null,
          status: shortText(item.status, 30),
          summary: shortText(item.summary, 500),
          error_code: typeof item.error_code === "string" ? shortText(item.error_code, 100) : null,
          is_mock: Boolean(item.is_mock),
        })),
        tool_call_records: safeToolRecords(loop.tool_call_records),
        agent_invocation_records: (loop.agent_invocation_records || []).slice(0, 40).map((item) => ({
          agent_name: shortText(item.agent_name, 100),
          status: shortText(item.status, 30),
          provider_name: shortText(item.provider_name, 100),
          model_name: item.model_name ? shortText(item.model_name, 100) : null,
          duration_ms: item.duration_ms,
          is_mock: item.is_mock,
          error_code: item.error_code ? shortText(item.error_code, 100) : null,
        })),
        final_result: loop.final_result ? safeFinalResult(loop.final_result) : null,
      } : null,
    },
    change: result.change ? safeChange(result.change) : {},
  };
}

function requestSummary(result: WorkflowResult): string {
  const explicit = result.workflow.change_reason;
  if (typeof explicit === "string") return shortText(explicit, 300);
  const intent = result.workflow.revision_intent as Record<string, unknown> | undefined;
  if (typeof intent?.original_request === "string") return shortText(intent.original_request, 300);
  const request = result.candidate?.planning_request;
  if (request) {
    const dates = request.start_date && request.end_date
      ? ` ${request.start_date} 至 ${request.end_date}`
      : "";
    return shortText(`${request.destination || "行程规划"}${dates}`, 300);
  }
  return shortText(String(result.workflow.status || result.workflow.loop_status || "工作流请求"), 300);
}

function safeToolRecords(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 64).map((item) => {
    const record = asRecord(item);
    return {
      name: shortText(record.name || record.tool_name || "tool", 100),
      invocation_id: typeof record.invocation_id === "string" ? shortText(record.invocation_id, 100) : undefined,
      status: typeof record.status === "string" ? shortText(record.status, 30) : undefined,
      origin: typeof record.origin === "string" ? shortText(record.origin, 30) : undefined,
      provider_name: typeof record.provider_name === "string" ? shortText(record.provider_name, 100) : undefined,
      is_mock: Boolean(record.is_mock),
      error_code: typeof record.error_code === "string" ? shortText(record.error_code, 100) : undefined,
    };
  });
}

function safeChange(value: Record<string, unknown>): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const key of [
    "added_place_ids", "removed_place_ids", "moved_place_ids", "changed_day_dates",
    "old_distance_m", "new_distance_m", "distance_delta_m", "old_duration_s",
    "new_duration_s", "duration_delta_s",
  ]) {
    const item = value[key];
    if (Array.isArray(item)) result[key] = item.slice(0, 100).map((entry) => shortText(entry, 120));
    else if (typeof item === "number" || typeof item === "string") result[key] = item;
  }
  return result;
}

function safeFinalResult(value: Record<string, unknown>): Record<string, unknown> {
  const summary = typeof value.summary === "string" ? shortText(value.summary, 1_000) : undefined;
  return summary ? { summary } : { available: true };
}

function boundedStrings(value: unknown, limit: number): string[] {
  return Array.isArray(value) ? value.slice(0, limit).map((item) => shortText(item, 500)) : [];
}

function shortText(value: unknown, maximum: number): string {
  const text = String(value ?? "");
  return text.length <= maximum ? text : `${text.slice(0, maximum - 1)}…`;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function isWorkflowSnapshot(value: unknown): value is WorkflowSnapshot {
  const snapshot = asRecord(value);
  const workflow = asRecord(snapshot.workflow);
  const loop = workflow.loop_trace === null ? null : asRecord(workflow.loop_trace);
  return snapshot.snapshot_version === SNAPSHOT_VERSION
    && typeof snapshot.saved_at === "string"
    && typeof snapshot.workflow_type === "string"
    && typeof snapshot.request_summary === "string"
    && typeof workflow.status === "string"
    && Array.isArray(workflow.critic_findings)
    && Array.isArray(workflow.agent_invocations)
    && Array.isArray(workflow.tool_invocations)
    && (workflow.loop_trace === null || (loop !== null &&
      typeof loop.loop_id === "string"
      && typeof loop.task_id === "string"
      && typeof loop.status === "string"
      && Array.isArray(loop.events)
      && Array.isArray(loop.execution_results)
      && Array.isArray(loop.critic_findings)
      && Array.isArray(loop.tool_call_records)
      && Array.isArray(loop.agent_invocation_records)
    ));
}
