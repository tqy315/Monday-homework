import { Activity, Bot, CircleHelp, Trash2, Wrench } from "lucide-react";
import { Link } from "react-router-dom";
import { Card, EmptyState, PageTitle, StatusPill } from "../components/Layout";
import { useCityQuest } from "../App";
import type { AgentLoopTraceEvent } from "../api/types";

function statusKind(status?: string): "neutral" | "success" | "warning" | "error" | "mock" {
  if (status === "succeeded" || status === "accepted") return "success";
  if (status === "failed" || status === "rejected" || status === "timed_out") return "error";
  if (status === "cancelled" || status === "max_iterations" || status === "running") return "warning";
  return "neutral";
}

function eventRole(event: AgentLoopTraceEvent): string {
  if (event.actor === "super_agent") return "Super Agent";
  if (event.actor.includes("critic")) return "Critic";
  if (event.event_type.startsWith("tool_")) return `Tool · ${event.tool_name || event.actor}`;
  if (event.agent_name || event.event_type.startsWith("agent_")) return `子 Agent · ${event.agent_name || event.actor}`;
  return event.actor;
}

export function AgentsPage() {
  const { workflow, workflowSource, clearWorkflow } = useCityQuest();
  const response = workflow?.workflow;
  const loop = response?.loop_trace;
  const events = loop?.events || [];
  const calls = loop?.tool_call_records || response?.tool_invocations || [];
  const invocations = loop?.agent_invocation_records || response?.agent_invocations || [];
  const status = loop?.status || response?.loop_status;
  const terminalReason = loop?.terminal_reason || response?.terminal_reason;

  return (
    <div className="workspace-page">
      <PageTitle
        eyebrow="工作流执行"
        title="Agent 协作"
        description={workflowSource === "restored"
          ? `上一次工作流结果 · ${String(response?.snapshot_request_summary || "本地展示快照")}`
          : "展示最近一次产品请求返回的 Super Agent Loop 执行记录。"}
        action={
          <div className="button-row">
            {workflowSource === "restored" && <StatusPill kind="warning">已恢复的历史展示</StatusPill>}
            {status && <StatusPill kind={statusKind(status)}>{status}</StatusPill>}
            {workflow && <button className="button ghost compact" onClick={clearWorkflow}><Trash2 size={14} />清除本地展示</button>}
          </div>
        }
      />
      {!loop ? (
        <Card>
          <EmptyState
            title="暂无 Super Agent Loop 记录"
            detail="完成一次行程地点候选请求后，这里会展示后端返回的真实决策、Agent、Tool 和 Critic 事件。"
          />
          <Link className="button secondary" to="/explore">前往探索</Link>
        </Card>
      ) : (
        <div className="agent-layout">
          <div className="agent-side">
            <Card>
              <h2><Activity size={18} /> Loop 状态</h2>
              {workflowSource === "restored" && <p className="small muted-text">这是浏览器保存的上次执行结果，不代表当前仍在运行。候选状态：{String(response?.candidate_status || "未关联候选")}。刷新不会重新调用 Agent 或 Tool。</p>}
              <div className="trace-meta">
                <span>Loop ID</span><code>{loop.loop_id}</code>
                <span>任务 ID</span><code>{loop.task_id}</code>
                <span>迭代</span><code>{loop.current_iteration} / {loop.max_iterations}</code>
                <span>终止原因</span><code>{terminalReason || "未提供"}</code>
              </div>
              {loop.final_result && (
                <pre className="loop-result">{JSON.stringify(loop.final_result, null, 2)}</pre>
              )}
            </Card>

            <Card>
              <h2><Bot size={18} /> Agent 调用</h2>
              {invocations.length ? (
                <div className="tool-records">
                  {invocations.map((invocation, index) => (
                    <div className="loop-invocation" key={`${invocation.agent_name}-${index}`}>
                      <strong>{invocation.agent_name}</strong>
                      <StatusPill kind={statusKind(invocation.status)}>{invocation.status}</StatusPill>
                      <span>
                        {invocation.provider_name}{invocation.model_name ? ` · ${invocation.model_name}` : ""}
                        {invocation.is_mock ? " · Mock" : ""}
                      </span>
                      {invocation.error_code && <code>{invocation.error_code}</code>}
                    </div>
                  ))}
                </div>
              ) : <p className="small muted-text">本次 Loop 没有 Agent invocation 记录。</p>}
            </Card>

            <Card>
              <h2><Wrench size={18} /> Tool 调用</h2>
              {calls.length ? (
                <div className="tool-records">
                  {calls.map((call, index) => (
                    <pre key={String(call.invocation_id || index)}>{JSON.stringify(call, null, 2)}</pre>
                  ))}
                </div>
              ) : <p className="small muted-text">本次 Loop 没有 Tool 调用记录。</p>}
            </Card>
          </div>

          <div className="agent-side">
            <Card>
              <h2><CircleHelp size={18} /> Critic findings</h2>
              {loop.critic_findings.length ? (
                <ul className="loop-findings">
                  {loop.critic_findings.map((finding, index) => <li key={`${index}-${finding}`}>{finding}</li>)}
                </ul>
              ) : <p className="small muted-text">Loop 没有返回未解决的 Critic findings。</p>}
            </Card>

            <Card>
              <h2><Activity size={18} /> 执行 Trace</h2>
              {events.length ? (
                <ol className="loop-events">
                  {events.map((event) => (
                    <li className="loop-event" key={event.event_id}>
                      <div className="loop-event-heading">
                        <strong>{eventRole(event)}</strong>
                        <StatusPill kind={statusKind(event.status)}>{event.status}</StatusPill>
                        <span>第 {event.iteration} 轮 · {event.event_type}</span>
                      </div>
                      <p>{event.summary}</p>
                      {event.error_code && <code>{event.error_code}</code>}
                    </li>
                  ))}
                </ol>
              ) : <p className="small muted-text">本次响应没有 Trace 事件。</p>}
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
