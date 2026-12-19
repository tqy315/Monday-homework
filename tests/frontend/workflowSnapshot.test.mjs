import test from "node:test";
import assert from "node:assert/strict";

import {
  clearLatestWorkflow,
  hydrateWorkflowSnapshot,
  loadLatestWorkflow,
  refreshRestoredCandidateStatus,
  saveLatestWorkflow,
  WORKFLOW_SNAPSHOT_KEY,
} from "../../frontend/src/state/workflowSnapshot.ts";

function installStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  globalThis.window = {
    localStorage: {
      getItem: (key) => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
      removeItem: (key) => values.delete(key),
    },
  };
  return values;
}

test("workflow snapshots restore only display records and refresh candidate state from the server", () => {
  const values = installStorage();
  const result = {
    workflow: {
      orchestrator: "super_agent_loop",
      status: "awaiting_user_confirmation",
      task_id: "task-1",
      loop_status: "succeeded",
      terminal_reason: "success",
      is_mock: true,
      change_reason: "Move the stop to day two",
      loop_trace: {
        loop_id: "loop-1",
        task_id: "task-1",
        status: "succeeded",
        current_iteration: 2,
        max_iterations: 8,
        critic_findings: [],
        events: [{
          event_id: "event-1", iteration: 1, event_type: "agent_completed",
          actor: "route_agent", timestamp: "2026-12-17T00:00:00Z",
          status: "succeeded", summary: "Route candidate prepared",
        }],
        execution_results: [{
          iteration: 1, actor: "route_agent", action: "call_agent",
          status: "succeeded", summary: "Route candidate prepared",
          result: { secret: "must not persist", raw_response: "unneeded" },
        }],
        tool_call_records: [{ name: "legacy_removed_tool", status: "succeeded", api_key: "never persist" }],
        agent_invocation_records: [],
        final_result: { summary: "A candidate is ready", large_payload: "unneeded" },
      },
      tool_invocations: [{ name: "legacy_removed_tool", status: "succeeded", api_key: "never persist" }],
      agent_invocations: [],
      critic_findings: [],
    },
    current: null,
    candidate: {
      itinerary_id: "itinerary-1", version_number: 4,
      status: "candidate", planning_request: { destination: "长沙" },
    },
    change: { added_place_ids: ["place-1"] },
  };

  saveLatestWorkflow(result);
  const serialized = values.get(WORKFLOW_SNAPSHOT_KEY);
  assert.ok(serialized);
  assert.equal(serialized.includes("must not persist"), false);
  assert.equal(serialized.includes("never persist"), false);

  const loaded = loadLatestWorkflow();
  assert.equal(loaded.error, false);
  assert.equal(loaded.snapshot.workflow_type, "super_agent_loop");
  const restored = hydrateWorkflowSnapshot(loaded.snapshot);
  assert.equal(restored.workflow.restored_from_snapshot, true);
  assert.equal(restored.candidate, null);
  assert.equal(restored.workflow.loop_trace.events.length, 1);

  const current = { itinerary_id: "itinerary-1", version_number: 2 };
  const history = [
    { itinerary_id: "itinerary-1", version_number: 4, status: "rejected" },
  ];
  const synchronized = refreshRestoredCandidateStatus(restored, current, history);
  assert.equal(synchronized.workflow.candidate_status, "rejected");
  assert.equal(synchronized.workflow.candidate_status_refreshed, true);

  clearLatestWorkflow();
  assert.equal(loadLatestWorkflow().snapshot, null);
});

test("invalid or corrupt workflow snapshots are safely discarded", () => {
  const values = installStorage({ [WORKFLOW_SNAPSHOT_KEY]: "{broken json" });
  const loaded = loadLatestWorkflow();
  assert.equal(loaded.snapshot, null);
  assert.equal(loaded.error, true);
  assert.equal(values.has(WORKFLOW_SNAPSHOT_KEY), false);
});
