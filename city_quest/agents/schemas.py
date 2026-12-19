"""Typed Agent inputs, structured plans, results, and execution trace records."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


class TaskStatus(StrEnum):
    """Lifecycle states for one Super Agent workflow task."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    MAX_ITERATIONS = "max_iterations"


class AgentLoopStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    MAX_ITERATIONS = "max_iterations"


class CriticReviewStatus(StrEnum):
    """Whether the current workflow evidence has a successful Critic decision."""

    NOT_REVIEWED = "not_reviewed"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVIEW_FAILED = "review_failed"


class AgentLoopAction(StrEnum):
    CALL_AGENT = "call_agent"
    CALL_TOOL = "call_tool"
    FINISH = "finish"
    FAIL = "fail"


class AgentLoopTerminalReason(StrEnum):
    SUCCESS = "success"
    AGENT_FAILED = "agent_failed"
    PROVIDER_NOT_CONFIGURED = "provider_not_configured"
    PROVIDER_ERROR = "provider_error"
    INVALID_DECISION = "invalid_decision"
    CRITIC_REJECTED = "critic_rejected"
    MAX_ITERATIONS = "max_iterations"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    REPEATED_ACTION = "repeated_action"
    AGENT_REQUESTED_FAILURE = "agent_requested_failure"


class AgentLoopEventType(StrEnum):
    LOOP_STARTED = "loop_started"
    DECISION_STARTED = "decision_started"
    DECISION_COMPLETED = "decision_completed"
    AGENT_STARTED = "agent_started"
    AGENT_COMPLETED = "agent_completed"
    TOOL_STARTED = "tool_started"
    TOOL_COMPLETED = "tool_completed"
    CRITIC_STARTED = "critic_started"
    CRITIC_COMPLETED = "critic_completed"
    ITERATION_COMPLETED = "iteration_completed"
    LOOP_COMPLETED = "loop_completed"
    LOOP_FAILED = "loop_failed"
    LOOP_CANCELLED = "loop_cancelled"


class ItineraryRevisionIntent(BaseModel):
    """Structured interpretation of one natural-language itinerary change."""

    model_config = ConfigDict(extra="forbid")

    modification_type: Literal[
        "remove_stop", "add_stop", "move_stop", "reorder_stops",
        "adjust_pace", "adjust_day", "general_revision",
    ]
    target_date: str | None = None
    target_place_ids: list[str] = Field(default_factory=list, max_length=100)
    search_keywords: str | None = Field(default=None, max_length=120)
    target_order: list[str] = Field(default_factory=list, max_length=100)
    target_time_constraints: list[str] = Field(default_factory=list, max_length=20)
    must_preserve_place_ids: list[str] = Field(default_factory=list, max_length=100)
    clarification_required: bool = False
    clarification_questions: list[str] = Field(default_factory=list, max_length=5)
    original_request: str = Field(min_length=1, max_length=2_000)


class SuperAgentDecision(BaseModel):
    """One schema-validated next action selected by the Super Agent."""

    model_config = ConfigDict(extra="forbid")

    action: AgentLoopAction
    rationale: str = Field(min_length=1, max_length=500)
    tool_name: str | None = Field(default=None, min_length=2, max_length=100)
    agent_name: str | None = Field(default=None, min_length=2, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    final_result: dict[str, Any] | None = None
    failure_reason: str | None = Field(default=None, max_length=500)
    revision_intent: ItineraryRevisionIntent | None = None

    @model_validator(mode="after")
    def action_has_only_its_required_target(self) -> "SuperAgentDecision":
        if self.action == AgentLoopAction.CALL_TOOL:
            if not self.tool_name or self.agent_name or self.final_result is not None:
                raise ValueError("call_tool requires tool_name and cannot set agent_name or final_result")
        elif self.action == AgentLoopAction.CALL_AGENT:
            if not self.agent_name or self.tool_name or self.final_result is not None:
                raise ValueError("call_agent requires agent_name and cannot set tool_name or final_result")
        elif self.action == AgentLoopAction.FINISH:
            if self.tool_name or self.agent_name or self.failure_reason:
                raise ValueError("finish cannot set a tool, agent, or failure_reason")
        elif self.action == AgentLoopAction.FAIL:
            if not self.failure_reason or self.tool_name or self.agent_name:
                raise ValueError("fail requires failure_reason and cannot set a tool or agent")
        return self


class AgentTask(BaseModel):
    """User task plus explicit runtime permissions and available tools."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    request_id: str
    correlation_id: str
    instruction: str = Field(min_length=1, max_length=4_000)
    critic_guidance: str = Field(default="", max_length=2_000)
    context: dict[str, Any] = Field(default_factory=dict)
    agent_name: str = "super_agent"
    permissions: set[str] = Field(default_factory=set)
    allowed_tool_names: set[str] = Field(default_factory=set)
    required_tool_names: set[str] = Field(default_factory=set)
    required_tool_after_agent_names: set[str] = Field(default_factory=set)
    allowed_agent_names: set[str] = Field(default_factory=set)
    required_agent_names: set[str] = Field(default_factory=set)
    skill_names: list[str] = Field(default_factory=lambda: ["city_quest_general", "tool_use_safety"])
    max_iterations: int | None = Field(default=None, ge=1, le=8)
    timeout_seconds: float = Field(default=30, gt=0, le=300)
    requires_revision_intent: bool = False
    review_successful_actions_immediately: bool = True
    finish_after_approved_action: bool = False


class ToolCallPlan(BaseModel):
    """Provider-produced request for one already registered tool."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(min_length=2, max_length=100)
    arguments: dict[str, Any]
    rationale: str = Field(min_length=1, max_length=500)


class AgentToolPlan(BaseModel):
    """Structured Agent decision with bounded tool calls and a completion note."""

    model_config = ConfigDict(extra="forbid")

    calls: list[ToolCallPlan] = Field(default_factory=list, max_length=5)
    response_without_tools: str | None = Field(default=None, max_length=2_000)


class AgentToolResult(BaseModel):
    """One locally or remotely executed tool output attached to its trace."""

    tool_name: str
    output: dict[str, Any]
    invocation_id: str
    status: Literal["succeeded"]
    is_mock: bool = False


class AgentInvocationRecord(BaseModel):
    """Safe per-agent execution timing, provider, skills, and failure details."""

    agent_name: str
    status: Literal["succeeded", "failed", "timed_out"]
    request_id: str
    correlation_id: str
    duration_ms: float = Field(ge=0)
    provider_name: str
    model_name: str | None = None
    provider_attempts: int = Field(default=0, ge=0)
    is_mock: bool = False
    loaded_skills: list[dict[str, str]] = Field(default_factory=list)
    tool_invocation_ids: list[str] = Field(default_factory=list)
    error_code: str | None = None


class AgentResult(BaseModel):
    """Structured child-Agent result consumed by the workflow and Critic."""

    agent_name: str
    summary: str
    tool_results: list[AgentToolResult] = Field(default_factory=list)
    call_record: dict[str, Any] | None = None
    invocation: AgentInvocationRecord
    is_mock: bool = False


class WorkflowReview(BaseModel):
    """Critic output tied to concrete workflow calls and returned tool values."""

    model_config = ConfigDict(extra="forbid")

    accepted: StrictBool = Field(
        description=(
            "Required boolean decision. True only when the supplied evidence passes all checks "
            "for the current workflow stage. False when required evidence is missing or invalid."
        ),
    )
    findings: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="Concise evidence-based findings. Use an empty list when there are no findings.",
    )
    checked_tool_invocations: list[str] = Field(
        default_factory=list,
        max_length=64,
        description="Names or identifiers of tool invocation evidence actually checked.",
    )


class WorkflowTaskRecord(BaseModel):
    """Observable task lifecycle, result, review, and isolated agent failures."""

    task_id: str
    request_id: str
    correlation_id: str
    status: TaskStatus
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    agent_invocations: list[AgentInvocationRecord] = Field(default_factory=list)
    tool_invocations: list[dict[str, Any]] = Field(default_factory=list)
    child_results: list[AgentResult] = Field(default_factory=list)
    review: WorkflowReview | None = None
    errors: list[dict[str, str]] = Field(default_factory=list)
    summary: str = ""
    loop_state: "AgentLoopState | None" = None


class AgentLoopExecution(BaseModel):
    """Bounded summary of one tool or child-Agent action."""

    iteration: int = Field(ge=1)
    actor: str
    action: AgentLoopAction
    status: Literal["succeeded", "failed", "rejected", "timed_out"]
    summary: str = Field(max_length=1_200)
    result: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    is_mock: bool = False
    tool_name: str | None = None


class AgentLoopChildResult(BaseModel):
    """A child Agent's bounded output and actual invocation metadata."""

    summary: str = Field(min_length=1, max_length=1_200)
    result: dict[str, Any] = Field(default_factory=dict)
    provider_name: str = "deterministic"
    model_name: str | None = None
    duration_ms: float = Field(default=0, ge=0)
    attempts: int = Field(default=0, ge=0)
    is_mock: bool = False
    loaded_skills: list[dict[str, str]] = Field(default_factory=list)


class AgentLoopTraceEvent(BaseModel):
    event_id: str
    loop_id: str
    iteration: int = Field(ge=0)
    event_type: AgentLoopEventType
    actor: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: str
    summary: str = Field(max_length=500)
    tool_name: str | None = None
    agent_name: str | None = None
    error_code: str | None = None


class AgentLoopState(BaseModel):
    """In-memory state and bounded execution trace for one Super Agent Loop."""

    loop_id: str
    task_id: str
    original_task: str
    status: AgentLoopStatus = AgentLoopStatus.RUNNING
    current_iteration: int = 0
    max_iterations: int = Field(ge=1)
    current_context: dict[str, Any] = Field(default_factory=dict)
    execution_results: list[AgentLoopExecution] = Field(default_factory=list)
    critic_findings: list[str] = Field(default_factory=list)
    critic_review_status: CriticReviewStatus = CriticReviewStatus.NOT_REVIEWED
    critic_review: WorkflowReview | None = None
    critic_error_code: str | None = None
    tool_call_records: list[dict[str, Any]] = Field(default_factory=list)
    agent_invocation_records: list[AgentInvocationRecord] = Field(default_factory=list)
    events: list[AgentLoopTraceEvent] = Field(default_factory=list)
    final_result: dict[str, Any] | None = None
    terminal_reason: AgentLoopTerminalReason | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None

    def trace_payload(self) -> dict[str, Any]:
        """Return an API-safe trace without the original task or full working context."""
        return {
            "loop_id": self.loop_id,
            "task_id": self.task_id,
            "status": self.status.value,
            "current_iteration": self.current_iteration,
            "max_iterations": self.max_iterations,
            "terminal_reason": self.terminal_reason.value if self.terminal_reason else None,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "execution_results": [item.model_dump(mode="json") for item in self.execution_results],
            "critic_findings": list(self.critic_findings),
            "critic_review_status": self.critic_review_status.value,
            "critic_review": self.critic_review.model_dump(mode="json") if self.critic_review else None,
            "critic_error_code": self.critic_error_code,
            "tool_call_records": list(self.tool_call_records),
            "agent_invocation_records": [
                item.model_dump(mode="json") for item in self.agent_invocation_records
            ],
            "events": [
                item.model_dump(mode="json")
                for item in sorted(self.events, key=lambda event: event.timestamp)
            ],
            "final_result": self.final_result,
        }


WorkflowTaskRecord.model_rebuild()
