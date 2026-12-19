"""Finite stateful Super Agent Loop over the shared Agents and Tool Registry."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from city_quest.agents.implementations import ToolCallingAgent, WorkflowCriticAgent
from city_quest.agents.runtime import AgentActionInputError, AgentExecution, AgentExecutionContext
from city_quest.agents.schemas import (
    AgentInvocationRecord,
    AgentLoopAction,
    AgentLoopChildResult,
    AgentLoopEventType,
    AgentLoopExecution,
    AgentLoopState,
    AgentLoopStatus,
    AgentLoopTerminalReason,
    AgentLoopTraceEvent,
    CriticReviewStatus,
    AgentResult,
    AgentTask,
    SuperAgentDecision,
    TaskStatus,
    WorkflowReview,
    WorkflowTaskRecord,
)
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.registry import (
    ToolExecutionContext,
    ToolExecutionError,
    ToolExecutionRecord,
    ToolRegistry,
)

logger = logging.getLogger(__name__)

LoopAgentHandler = Callable[
    [dict[str, Any], AgentExecutionContext],
    Awaitable[AgentLoopChildResult],
]


class _LoopCancelled(Exception):
    pass


class SuperAgentOrchestrator:
    """Make one fresh model decision per iteration and feed back execution reviews."""

    MAX_ITERATIONS_HARD_LIMIT = 8
    MAX_STATE_CONTEXT_CHARS = 12_000
    MAX_TRACE_EVENTS = 128
    MAX_TOOL_RECORDS = 64

    def __init__(
        self,
        *,
        provider,
        registry: ToolRegistry,
        skill_loader: SkillsLoader,
        max_iterations: int = 6,
        max_execution_seconds: float = 90,
    ) -> None:
        if not 1 <= max_iterations <= self.MAX_ITERATIONS_HARD_LIMIT:
            raise ValueError(
                f"max_iterations must be between 1 and {self.MAX_ITERATIONS_HARD_LIMIT}"
            )
        if max_execution_seconds <= 0:
            raise ValueError("max_execution_seconds must be positive")
        self.registry = registry
        self.provider_name = provider.name
        self.max_iterations = max_iterations
        self.max_execution_seconds = max_execution_seconds
        self.tool_agent = ToolCallingAgent(provider, skill_loader, registry)
        self.critic_agent = WorkflowCriticAgent(provider, skill_loader)

    async def run(
        self,
        task: AgentTask,
        *,
        agents: dict[str, LoopAgentHandler] | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> WorkflowTaskRecord:
        """Run a finite decision/action/critic loop and return its actual trace."""
        loop_id = str(uuid4())
        max_iterations = min(task.max_iterations or self.max_iterations, self.max_iterations)
        max_seconds = min(task.timeout_seconds, self.max_execution_seconds)
        now = datetime.now(timezone.utc)
        state = AgentLoopState(
            loop_id=loop_id,
            task_id=task.task_id,
            original_task=task.instruction,
            max_iterations=max_iterations,
            current_context={
                "required_agent_names": sorted(task.required_agent_names),
                "required_tool_names": sorted(task.required_tool_names),
                "required_tool_after_agent_names": sorted(task.required_tool_after_agent_names),
            },
            started_at=now,
        )
        context = AgentExecutionContext(
            task_id=task.task_id,
            request_id=task.request_id,
            correlation_id=task.correlation_id,
            permissions=frozenset(task.permissions),
            allowed_tool_names=frozenset(task.allowed_tool_names),
        )
        child_handlers = agents or {}
        available_agents = sorted(
            name for name in task.allowed_agent_names if name in child_handlers
        )
        deadline = time.monotonic() + max_seconds
        prior_critic: WorkflowReview | None = None
        previous_action_signatures: set[str] = set()
        child_results: list[AgentResult] = []
        errors: list[dict[str, str]] = []
        latest_decision: SuperAgentDecision | None = None
        self._event(state, AgentLoopEventType.LOOP_STARTED, "super_agent", "running", "Loop started.")

        try:
            for iteration in range(1, max_iterations + 1):
                if self._is_cancelled(cancel_event):
                    self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
                    break

                state.current_iteration = iteration
                expected_decision_ms = _recent_agent_duration_ms(state, self.tool_agent.name)
                if expected_decision_ms is not None and remaining * 1000 < (expected_decision_ms * 1.25 + 250):
                    summary = (
                        f"Super Agent decision was not started: {remaining:.2f}s remain, "
                        f"below the recent {expected_decision_ms / 1000:.2f}s call duration with safety margin."
                    )
                    self._event(
                        state, AgentLoopEventType.DECISION_STARTED, "super_agent", "skipped",
                        "Remaining Loop time is below the recent Super Agent call duration with safety margin.",
                    )
                    self._append_result(state, AgentLoopExecution(
                        iteration=iteration,
                        actor="super_agent",
                        action=AgentLoopAction.FAIL,
                        status="timed_out",
                        summary=summary,
                        error_code="insufficient_deadline_budget",
                    ))
                    self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
                    break
                self._event(
                    state, AgentLoopEventType.DECISION_STARTED, "super_agent", "running",
                    f"Requesting decision for iteration {iteration} of {max_iterations}.",
                )
                decision_started = time.perf_counter()
                try:
                    available_tools = self.registry.describe_available(
                        permissions=set(task.permissions),
                        allowed_names=set(task.allowed_tool_names),
                    )
                    agent_execution = await _await_controlled(
                        self.tool_agent.decide_next(
                            task,
                            replace(
                                context,
                                loop_iteration=iteration,
                                loop_remaining_seconds=remaining,
                            ),
                            state,
                            available_agent_names=available_agents,
                            state_context=self._decision_context(state, available_tools, available_agents),
                        ),
                        remaining,
                        cancel_event,
                    )
                except _LoopCancelled:
                    self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)
                    break
                except asyncio.TimeoutError:
                    self._failure_invocation(
                        state, task, self.tool_agent.name, "timed_out", ErrorCode.PROVIDER_TIMEOUT.value,
                        decision_started,
                        model_name=getattr(self.tool_agent.provider, "model", None),
                    )
                    self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
                    break
                except (ProviderError, ValidationError) as error:
                    code = error.code.value if isinstance(error, ProviderError) else ErrorCode.INVALID_PROVIDER_RESPONSE.value
                    self._failure_invocation(
                        state, task, self.tool_agent.name, "failed", code, decision_started,
                        provider_attempts=error.attempt_count if isinstance(error, ProviderError) else 0,
                        elapsed_ms=error.elapsed_ms if isinstance(error, ProviderError) else None,
                    )
                    if code == ErrorCode.INVALID_PROVIDER_RESPONSE.value and iteration < max_iterations:
                        finding = f"The Super Agent returned an invalid decision schema ({code})."
                        self._append_result(state, AgentLoopExecution(
                            iteration=iteration, actor="super_agent", action=AgentLoopAction.FAIL,
                            status="failed", summary=finding, error_code=code,
                        ))
                        state.critic_findings = [finding]
                        prior_critic = await self._review_state(
                            state, task, context, errors=[{"agent_name": "super_agent", "error_code": code}],
                            deadline=deadline, cancel_event=cancel_event,
                        )
                        if prior_critic is None and time.monotonic() >= deadline:
                            self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
                            break
                        continue
                    reason = (
                        AgentLoopTerminalReason.INVALID_DECISION
                        if code == ErrorCode.INVALID_PROVIDER_RESPONSE.value
                        else AgentLoopTerminalReason.PROVIDER_NOT_CONFIGURED
                        if code == ErrorCode.PROVIDER_NOT_CONFIGURED.value
                        else AgentLoopTerminalReason.PROVIDER_ERROR
                    )
                    errors.append({"agent_name": "super_agent", "error_code": code})
                    if code == ErrorCode.PROVIDER_TIMEOUT.value:
                        self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
                    else:
                        self._terminate(state, AgentLoopStatus.FAILED, reason)
                    break
                except asyncio.CancelledError:
                    self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)
                    break
                except Exception as error:
                    logger.error(
                        "Super Agent decision failed",
                        extra={
                            "agent_name": self.tool_agent.name,
                            "request_stage": "super_agent_decision",
                            "provider_name": self.provider_name,
                            "model_name": getattr(self.tool_agent.provider, "model", None),
                            "exception_type": type(error).__name__,
                            "safe_error_message": _safe_exception_text(error),
                            "duration_ms": (time.perf_counter() - decision_started) * 1000,
                            "loop_iteration": iteration,
                            "retry_attempts": 0,
                            "retryable": False,
                            "request_id": task.request_id,
                            "correlation_id": task.correlation_id,
                            "error_code": "agent_failed",
                        },
                    )
                    self._failure_invocation(
                        state, task, self.tool_agent.name, "failed", "agent_failed", decision_started,
                        model_name=getattr(self.tool_agent.provider, "model", None),
                    )
                    errors.append({"agent_name": "super_agent", "error_code": "agent_failed"})
                    self._terminate(state, AgentLoopStatus.FAILED, AgentLoopTerminalReason.AGENT_FAILED)
                    break

                latest_decision = agent_execution.output  # type: ignore[assignment]
                decision_invocation = AgentInvocationRecord(
                    agent_name="super_agent",
                    status="succeeded",
                    request_id=task.request_id,
                    correlation_id=task.correlation_id,
                    duration_ms=agent_execution.duration_ms,
                    provider_name=agent_execution.provider_name,
                    model_name=agent_execution.model_name,
                    provider_attempts=agent_execution.attempts,
                    is_mock=agent_execution.is_mock,
                    loaded_skills=[
                        {"name": skill.metadata.name, "version": skill.metadata.version}
                        for skill in agent_execution.skills
                    ],
                )
                state.agent_invocation_records.append(decision_invocation)
                if task.requires_revision_intent and iteration == 1:
                    if latest_decision.revision_intent is None:
                        errors.append({
                            "agent_name": "super_agent",
                            "error_code": "revision_intent_missing",
                        })
                        state.critic_findings = [
                            "The Super Agent did not return the required structured revision intent."
                        ]
                        self._terminate(
                            state,
                            AgentLoopStatus.FAILED,
                            AgentLoopTerminalReason.INVALID_DECISION,
                        )
                        break
                    state.current_context["revision_intent"] = latest_decision.revision_intent.model_dump(mode="json")
                    task.context["revision_intent"] = latest_decision.revision_intent.model_dump(mode="json")
                    if latest_decision.revision_intent.modification_type == "add_stop":
                        planning_request = task.context.get("planning_request") or {}
                        pace = str(planning_request.get("pace", "moderate"))
                        max_stops = {"relaxed": 3, "moderate": 4, "packed": 5}.get(pace, 4)
                        target_date = latest_decision.revision_intent.target_date
                        full_days = []
                        for day in task.context.get("daily_plan", []):
                            day_date = day.get("date") if isinstance(day, dict) else day.date.isoformat()
                            stop_count = len(day.get("stops", [])) if isinstance(day, dict) else len(day.stops)
                            if target_date is None or str(day_date) == target_date:
                                full_days.append(stop_count >= max_stops)
                        if full_days and all(full_days):
                            revised_intent = latest_decision.revision_intent.model_copy(update={
                                "clarification_required": True,
                                "clarification_questions": [
                                    f"{target_date or '目标日期'} 已达到 {pace} 节奏每天最多 {max_stops} 个地点。",
                                    "请指定要替换的现有地点，或确认调整节奏/日期后再添加新地点。",
                                ],
                            })
                            state.current_context["revision_intent"] = revised_intent.model_dump(mode="json")
                            task.context["revision_intent"] = revised_intent.model_dump(mode="json")
                self._event(
                    state, AgentLoopEventType.DECISION_COMPLETED, "super_agent", "succeeded",
                    latest_decision.rationale,
                    tool_name=latest_decision.tool_name,
                    agent_name=latest_decision.agent_name,
                )

                if (
                    task.requires_revision_intent
                    and iteration == 1
                    and latest_decision.revision_intent is not None
                    and latest_decision.revision_intent.clarification_required
                ):
                    state.final_result = {
                        "clarification_required": True,
                        "questions": latest_decision.revision_intent.clarification_questions,
                    }
                    self._terminate(state, AgentLoopStatus.SUCCEEDED, AgentLoopTerminalReason.SUCCESS)
                    break

                if latest_decision.action == AgentLoopAction.FAIL:
                    errors.append({
                        "agent_name": "super_agent",
                        "error_code": latest_decision.failure_reason or "agent_requested_failure",
                    })
                    self._terminate(
                        state, AgentLoopStatus.FAILED,
                        AgentLoopTerminalReason.AGENT_REQUESTED_FAILURE,
                    )
                    break

                if latest_decision.action == AgentLoopAction.FINISH:
                    completed_agents = {
                        item.agent_name for item in state.agent_invocation_records
                        if item.status == "succeeded"
                    }
                    missing_agents = sorted(task.required_agent_names - completed_agents)
                    completed_tools = {
                        item.get("name") for item in state.tool_call_records
                        if item.get("status") == "succeeded"
                    }
                    missing_tools = sorted(task.required_tool_names - completed_tools)
                    latest_required_agent_iteration = max(
                        (
                            item.iteration for item in state.execution_results
                            if item.actor in task.required_tool_after_agent_names
                            and item.status == "succeeded"
                        ),
                        default=0,
                    )
                    if latest_required_agent_iteration:
                        completed_tools_after_agent = {
                            item.tool_name for item in state.execution_results
                            if item.action == AgentLoopAction.CALL_TOOL
                            and item.status == "succeeded"
                            and item.iteration > latest_required_agent_iteration
                        }
                        missing_tools = sorted(
                            set(missing_tools)
                            | (task.required_tool_names - completed_tools_after_agent)
                        )
                    if missing_agents or missing_tools:
                        missing_requirements = []
                        if missing_agents:
                            missing_requirements.append(
                                "Required child Agent has not completed: " + ", ".join(missing_agents)
                            )
                        if missing_tools:
                            missing_requirements.append(
                                "Required Tool has not completed: " + ", ".join(missing_tools)
                            )
                        finding = " ".join(missing_requirements)
                        state.current_context["required_agents_missing"] = missing_agents
                        state.current_context["required_tools_missing"] = missing_tools
                        state.critic_findings = [finding]
                        self._append_result(state, AgentLoopExecution(
                            iteration=iteration,
                            actor="super_agent",
                            action=AgentLoopAction.FINISH,
                            status="rejected",
                            summary=finding,
                            error_code="required_agent_not_run",
                        ))
                        prior_critic = await self._review_state(
                            state, task, context,
                            errors=errors + [{
                                "agent_name": "super_agent",
                                "error_code": "required_action_not_run",
                            }],
                            deadline=deadline,
                            cancel_event=cancel_event,
                        )
                        if state.status in {AgentLoopStatus.CANCELLED, AgentLoopStatus.TIMED_OUT}:
                            break
                        self._event(
                            state, AgentLoopEventType.ITERATION_COMPLETED,
                            "super_agent", "continued", finding,
                            error_code="required_action_not_run",
                        )
                        continue
                    state.final_result = _safe_data(
                        latest_decision.final_result
                        or (state.execution_results[-1].result if state.execution_results else {})
                    )
                    prior_critic = await self._review_state(
                        state, task, context,
                        errors=errors,
                        proposed_finish=latest_decision.final_result,
                        deadline=deadline,
                        cancel_event=cancel_event,
                    )
                    if state.status in {AgentLoopStatus.CANCELLED, AgentLoopStatus.TIMED_OUT}:
                        state.final_result = None
                        break
                    if (
                        prior_critic is not None
                        and prior_critic.accepted
                        and state.critic_review_status == CriticReviewStatus.APPROVED
                    ):
                        self._terminate(state, AgentLoopStatus.SUCCEEDED, AgentLoopTerminalReason.SUCCESS)
                        break
                    state.final_result = None
                    if state.critic_findings:
                        state.current_context["last_observation"] = _bounded_text(
                            "Critic did not approve the finish decision: " + "; ".join(state.critic_findings),
                            1_200,
                        )
                    self._event(
                        state, AgentLoopEventType.ITERATION_COMPLETED, "super_agent", "continue",
                        "Critic did not approve finish; its findings are available to the next decision.",
                    )
                    continue

                signature = self._action_signature(state, latest_decision)
                if signature in previous_action_signatures:
                    execution_result = AgentLoopExecution(
                        iteration=iteration,
                        actor="super_agent",
                        action=latest_decision.action,
                        status="rejected",
                        summary="Repeated action with the same parameters and decision state was not executed.",
                        error_code="repeated_action",
                    )
                    errors.append({"agent_name": "super_agent", "error_code": "repeated_action"})
                    self._append_result(state, execution_result)
                    state.current_context["last_observation"] = execution_result.summary
                    prior_critic = await self._review_state(
                        state, task, context, errors=errors, deadline=deadline,
                        cancel_event=cancel_event,
                    )
                    if state.status in {AgentLoopStatus.CANCELLED, AgentLoopStatus.TIMED_OUT}:
                        break
                    self._event(
                        state, AgentLoopEventType.ITERATION_COMPLETED, "super_agent", "continued",
                        "Repeated action was blocked and reported to Critic.",
                        error_code="repeated_action",
                    )
                    continue
                previous_action_signatures.add(signature)
                state.critic_review_status = CriticReviewStatus.NOT_REVIEWED
                state.critic_review = None
                state.critic_error_code = None

                execution_result, action_records, invocation, child_result = await self._execute_action(
                    task,
                    replace(
                        context,
                        loop_iteration=iteration,
                        loop_remaining_seconds=max(0.001, deadline - time.monotonic()),
                    ),
                    state,
                    latest_decision,
                    child_handlers,
                    deadline=deadline, cancel_event=cancel_event,
                )
                self._append_result(state, execution_result)
                state.tool_call_records.extend(action_records)
                state.tool_call_records = state.tool_call_records[-self.MAX_TOOL_RECORDS:]
                if invocation is not None:
                    state.agent_invocation_records.append(invocation)
                if child_result is not None:
                    child_results.append(child_result)
                if state.status in {AgentLoopStatus.CANCELLED, AgentLoopStatus.TIMED_OUT}:
                    break
                state.current_context["last_observation"] = _bounded_text(execution_result.summary, 1_200)
                should_review_successful_action = task.review_successful_actions_immediately or (
                    task.finish_after_approved_action and execution_result.actor == "route_agent"
                )
                if execution_result.status == "succeeded" and not should_review_successful_action:
                    self._event(
                        state, AgentLoopEventType.ITERATION_COMPLETED,
                        "super_agent", "continued",
                        "The successful action is recorded. The Super Agent will choose the next step, and the Critic will review the accumulated evidence before completion.",
                    )
                    continue
                prior_critic = await self._review_state(
                    state, task, context,
                    errors=errors + ([{"agent_name": execution_result.actor, "error_code": execution_result.error_code}]
                                     if execution_result.error_code else []),
                    deadline=deadline,
                    cancel_event=cancel_event,
                )
                if state.status in {AgentLoopStatus.CANCELLED, AgentLoopStatus.TIMED_OUT}:
                    break
                if (
                    task.finish_after_approved_action
                    and execution_result.status == "succeeded"
                    and execution_result.actor == "route_agent"
                    and prior_critic is not None
                    and prior_critic.accepted
                    and state.critic_review_status == CriticReviewStatus.APPROVED
                ):
                    state.final_result = _safe_data(execution_result.result)
                    self._terminate(state, AgentLoopStatus.SUCCEEDED, AgentLoopTerminalReason.SUCCESS)
                    break
                provider_failure = execution_result.result.get("provider_failure")
                if (
                    execution_result.status == "failed"
                    and isinstance(provider_failure, dict)
                    and provider_failure.get("retryable") is False
                ):
                    self._terminate(
                        state, AgentLoopStatus.FAILED, AgentLoopTerminalReason.PROVIDER_ERROR,
                    )
                    break
                self._event(
                    state, AgentLoopEventType.ITERATION_COMPLETED, "super_agent", "continued",
                    f"Iteration {iteration} completed; execution and Critic feedback are available to the next decision.",
                    error_code=execution_result.error_code,
                )
            else:
                self._terminate(
                    state, AgentLoopStatus.MAX_ITERATIONS, AgentLoopTerminalReason.MAX_ITERATIONS,
                )
        except asyncio.CancelledError:
            self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)

        if state.status == AgentLoopStatus.RUNNING:
            self._terminate(state, AgentLoopStatus.MAX_ITERATIONS, AgentLoopTerminalReason.MAX_ITERATIONS)

        return self._workflow_record(
            task, state, prior_critic, child_results, errors,
        )

    async def _execute_action(
        self,
        task: AgentTask,
        context: AgentExecutionContext,
        state: AgentLoopState,
        decision: SuperAgentDecision,
        agents: dict[str, LoopAgentHandler],
        *,
        deadline: float,
        cancel_event: asyncio.Event | None,
    ) -> tuple[AgentLoopExecution, list[dict[str, Any]], AgentInvocationRecord | None, AgentResult | None]:
        iteration = state.current_iteration
        if decision.action == AgentLoopAction.CALL_TOOL:
            tool_name = decision.tool_name or ""
            available = {
                item["name"] for item in self.registry.describe_available(
                    permissions=set(task.permissions),
                    allowed_names=set(task.allowed_tool_names),
                )
            }
            if tool_name not in task.allowed_tool_names or tool_name not in available:
                message = "The requested Tool is not registered and authorized for this task."
                return AgentLoopExecution(
                    iteration=iteration, actor="super_agent", action=decision.action,
                    status="rejected", summary=message, error_code="permission_denied",
                ), [], None, None
            self._event(state, AgentLoopEventType.TOOL_STARTED, "super_agent", "running", decision.rationale, tool_name=tool_name)
            remaining = max(0.001, deadline - time.monotonic())
            records_before = {
                item.invocation_id for item in self.registry.execution_records
                if item.correlation_id == task.correlation_id
            }
            try:
                result = await _await_controlled(
                    self.registry.execute(
                        tool_name,
                        decision.arguments,
                        ToolExecutionContext(
                            task_id=task.task_id,
                            request_id=task.request_id,
                            correlation_id=task.correlation_id,
                            actor="super_agent",
                            permissions=set(task.permissions),
                        ),
                    ),
                    remaining,
                    cancel_event,
                )
                record = result.record.model_dump(mode="json")
                output = _safe_data(result.output.model_dump(mode="json"))
                summary = _bounded_text(json.dumps(output, ensure_ascii=False, default=str), 1_000)
                execution = AgentLoopExecution(
                    iteration=iteration, actor="super_agent", action=decision.action,
                    status="succeeded", summary=summary, result=output,
                    is_mock=result.record.is_mock,
                    tool_name=tool_name,
                )
                self._event(state, AgentLoopEventType.TOOL_COMPLETED, "super_agent", "succeeded", summary, tool_name=tool_name)
                return execution, [record], None, None
            except _LoopCancelled:
                self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)
                return AgentLoopExecution(
                    iteration=iteration, actor="super_agent", action=decision.action,
                    status="failed", summary="Execution was cancelled.", error_code="cancelled",
                ), self._new_tool_records(records_before, task.correlation_id), None, None
            except asyncio.TimeoutError:
                self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
                return AgentLoopExecution(
                    iteration=iteration, actor="super_agent", action=decision.action,
                    status="timed_out", summary="The Loop execution deadline expired during Tool execution.",
                    error_code="timeout",
                ), self._new_tool_records(records_before, task.correlation_id), None, None
            except ToolExecutionError as error:
                record = error.record.model_dump(mode="json")
                self._event(
                    state, AgentLoopEventType.TOOL_COMPLETED, "super_agent", "failed",
                    "Tool Registry rejected or failed the requested Tool.",
                    tool_name=tool_name, error_code=error.code.value,
                )
                return AgentLoopExecution(
                    iteration=iteration, actor="super_agent", action=decision.action,
                    status="failed", summary=str(error), error_code=error.code.value,
                ), [record], None, None

        agent_name = decision.agent_name or ""
        handler = agents.get(agent_name)
        if agent_name not in task.allowed_agent_names or handler is None:
            return AgentLoopExecution(
                iteration=iteration, actor="super_agent", action=decision.action,
                status="rejected", summary="The requested child Agent is not authorized for this task.",
                error_code="agent_not_authorized",
            ), [], None, None

        remaining = max(0.0, deadline - time.monotonic())
        expected_agent_ms = _recent_agent_duration_ms(state, agent_name)
        if expected_agent_ms is not None and remaining * 1000 < (expected_agent_ms * 1.25 + 250):
            self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
            return AgentLoopExecution(
                iteration=iteration,
                actor=agent_name,
                action=decision.action,
                status="timed_out",
                summary=(
                    f"{agent_name} was not started: {remaining:.2f}s remain, below its recent "
                    f"{expected_agent_ms / 1000:.2f}s execution duration with safety margin."
                ),
                error_code="insufficient_deadline_budget",
            ), [], None, None

        self._event(state, AgentLoopEventType.AGENT_STARTED, "super_agent", "running", decision.rationale, agent_name=agent_name)
        before = {
            item.invocation_id for item in self.registry.execution_records
            if item.correlation_id == task.correlation_id
        }
        started = time.perf_counter()
        try:
            child = await _await_controlled(
                handler(decision.arguments, context),
                max(0.001, deadline - time.monotonic()),
                cancel_event,
            )
            new_tool_records = [
                item for item in self.registry.execution_records
                if item.correlation_id == task.correlation_id and item.invocation_id not in before
            ]
            tool_records = [item.model_dump(mode="json") for item in new_tool_records]
            self._record_child_tool_events(state, agent_name, new_tool_records)
            invocation = AgentInvocationRecord(
                agent_name=agent_name,
                status="succeeded",
                request_id=task.request_id,
                correlation_id=task.correlation_id,
                duration_ms=child.duration_ms or (time.perf_counter() - started) * 1000,
                provider_name=child.provider_name,
                model_name=child.model_name,
                provider_attempts=child.attempts,
                is_mock=child.is_mock,
                loaded_skills=child.loaded_skills,
                tool_invocation_ids=[item.invocation_id for item in new_tool_records],
            )
            output = _safe_data(child.result)
            execution = AgentLoopExecution(
                iteration=iteration, actor=agent_name, action=decision.action,
                status="succeeded", summary=_bounded_text(child.summary, 1_200),
                result=output, is_mock=child.is_mock or any(item.is_mock for item in new_tool_records),
            )
            self._event(state, AgentLoopEventType.AGENT_COMPLETED, agent_name, "succeeded", child.summary, agent_name=agent_name)
            child_result = AgentResult(
                agent_name=agent_name,
                summary=child.summary,
                tool_results=[],
                call_record={
                    "provider_name": child.provider_name,
                    "model_name": child.model_name,
                    "duration_ms": child.duration_ms or (time.perf_counter() - started) * 1000,
                    "attempts": child.attempts,
                    "is_mock": child.is_mock,
                },
                invocation=invocation,
                is_mock=execution.is_mock,
            )
            return execution, tool_records, invocation, child_result
        except _LoopCancelled:
            self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)
            return AgentLoopExecution(
                iteration=iteration, actor=agent_name, action=decision.action,
                status="failed", summary="Execution was cancelled.", error_code="cancelled",
            ), [], None, None
        except AgentActionInputError as error:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.warning(
                "child_agent_action_rejected",
                extra={
                    "agent_name": agent_name,
                    "request_stage": "child_input_validation",
                    "provider_name": self.provider_name,
                    "model_name": getattr(self.tool_agent.provider, "model", None),
                    "exception_type": type(error).__name__,
                    "safe_error_message": str(error)[:300],
                    "requested_place_ids": _requested_route_place_ids(agent_name, decision.arguments),
                    "duration_ms": duration_ms,
                    "loop_iteration": iteration,
                    "retry_attempts": 0,
                    "retryable": False,
                    "request_id": task.request_id,
                    "correlation_id": task.correlation_id,
                },
            )
            rejected_tool_records = self._new_tool_records(before, task.correlation_id)
            self._record_child_tool_events(
                state,
                agent_name,
                [ToolExecutionRecord.model_validate(item) for item in rejected_tool_records],
            )
            self._event(
                state, AgentLoopEventType.AGENT_COMPLETED, agent_name, "rejected",
                str(error)[:500], agent_name=agent_name, error_code="invalid_agent_arguments",
            )
            return AgentLoopExecution(
                iteration=iteration,
                actor=agent_name,
                action=decision.action,
                status="rejected",
                summary=str(error)[:1_200],
                result={
                    "route_place_ids_received": _requested_route_place_ids(agent_name, decision.arguments),
                } if agent_name == "route_agent" else {},
                error_code="invalid_agent_arguments",
            ), rejected_tool_records, None, None
        except ProviderError as error:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.error(
                "child_agent_provider_request_failed",
                extra={
                    "agent_name": agent_name,
                    "request_stage": "child_agent_execution",
                    "provider_name": error.provider,
                    "model_name": getattr(self.tool_agent.provider, "model", None),
                    "exception_type": type(error).__name__,
                    "safe_error_message": "Workflow Critic provider request failed.",
                    "duration_ms": duration_ms,
                    "loop_iteration": iteration,
                    "retry_attempts": error.attempt_count,
                    "retryable": error.retryable,
                    "request_id": task.request_id,
                    "correlation_id": task.correlation_id,
                    "error_code": error.code.value,
                },
            )
            failed_tool_records = self._new_tool_records(before, task.correlation_id)
            self._record_child_tool_events(
                state,
                agent_name,
                [ToolExecutionRecord.model_validate(item) for item in failed_tool_records],
            )
            invocation = self._failed_agent_invocation(
                task,
                agent_name,
                started,
                error.code.value,
                provider_name=error.provider,
                model_name=getattr(self.tool_agent.provider, "model", None),
                provider_attempts=error.attempt_count,
            )
            self._event(
                state, AgentLoopEventType.AGENT_COMPLETED, agent_name, "failed",
                error.message[:500], agent_name=agent_name, error_code=error.code.value,
            )
            return AgentLoopExecution(
                iteration=iteration,
                actor=agent_name,
                action=decision.action,
                status="failed",
                summary=error.message[:1_200],
                error_code=error.code.value,
            ), failed_tool_records, invocation, None
        except ToolExecutionError as error:
            duration_ms = (time.perf_counter() - started) * 1000
            provider_error = error.__cause__ if isinstance(error.__cause__, ProviderError) else None
            error_code = provider_error.code.value if provider_error else error.code.value
            provider_name = provider_error.provider if provider_error else "tool_registry"
            retry_attempts = provider_error.attempt_count if provider_error else 0
            retryable = provider_error.retryable if provider_error else False
            safe_message = provider_error.message if provider_error else str(error)
            logger.error(
                "child_agent_tool_failed",
                extra={
                    "agent_name": agent_name,
                    "request_stage": "tool_registry_execution",
                    "provider_name": provider_name,
                    "model_name": getattr(self.tool_agent.provider, "model", None),
                    "exception_type": type(provider_error or error).__name__,
                    "safe_error_message": safe_message[:300],
                    "duration_ms": duration_ms,
                    "loop_iteration": iteration,
                    "retry_attempts": retry_attempts,
                    "retryable": retryable,
                    "request_id": task.request_id,
                    "correlation_id": task.correlation_id,
                    "error_code": error_code,
                },
            )
            failed_tool_records = self._new_tool_records(before, task.correlation_id)
            self._record_child_tool_events(
                state,
                agent_name,
                [ToolExecutionRecord.model_validate(item) for item in failed_tool_records],
            )
            invocation = self._failed_agent_invocation(
                task,
                agent_name,
                started,
                error_code,
                provider_name=provider_name,
                model_name=getattr(self.tool_agent.provider, "model", None),
                provider_attempts=retry_attempts,
            )
            self._event(
                state, AgentLoopEventType.AGENT_COMPLETED, agent_name, "failed",
                safe_message[:500], agent_name=agent_name, error_code=error_code,
            )
            return AgentLoopExecution(
                iteration=iteration,
                actor=agent_name,
                action=decision.action,
                status="failed",
                summary=safe_message[:1_200],
                result={
                    "provider_failure": {
                        "provider_name": provider_name,
                        "retryable": retryable,
                        "attempts": retry_attempts,
                    },
                },
                error_code=error_code,
            ), failed_tool_records, invocation, None
        except asyncio.TimeoutError:
            failed_tool_records = self._new_tool_records(before, task.correlation_id)
            self._record_child_tool_events(
                state, agent_name,
                [ToolExecutionRecord.model_validate(item) for item in failed_tool_records],
            )
            self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
            return AgentLoopExecution(
                iteration=iteration, actor=agent_name, action=decision.action,
                status="timed_out", summary="The Loop execution deadline expired during Agent execution.",
                error_code="timeout",
            ), failed_tool_records, self._failed_agent_invocation(
                task,
                agent_name,
                started,
                "agent_timeout",
                provider_name=self.provider_name,
                model_name=getattr(self.tool_agent.provider, "model", None),
            ), None
        except Exception as error:
            logger.error(
                "Child Agent failed",
                extra={
                    "agent_name": agent_name,
                    "request_stage": "child_agent_execution",
                    "provider_name": self.provider_name,
                    "model_name": getattr(self.tool_agent.provider, "model", None),
                    "exception_type": type(error).__name__,
                    "safe_error_message": _safe_exception_text(error),
                    "duration_ms": (time.perf_counter() - started) * 1000,
                    "loop_iteration": iteration,
                    "retry_attempts": 0,
                    "retryable": False,
                    "request_id": task.request_id,
                    "correlation_id": task.correlation_id,
                    "error_code": "agent_failed",
                },
            )
            self._event(
                state, AgentLoopEventType.AGENT_COMPLETED, agent_name, "failed",
                _safe_exception_text(error), agent_name=agent_name, error_code="agent_failed",
            )
            failed_tool_records = self._new_tool_records(before, task.correlation_id)
            self._record_child_tool_events(
                state, agent_name,
                [ToolExecutionRecord.model_validate(item) for item in failed_tool_records],
            )
            return AgentLoopExecution(
                iteration=iteration, actor=agent_name, action=decision.action,
                status="failed", summary=_safe_exception_text(error), error_code="agent_failed",
            ), failed_tool_records, self._failed_agent_invocation(
                task,
                agent_name,
                started,
                "agent_failed",
                provider_name=self.provider_name,
                model_name=getattr(self.tool_agent.provider, "model", None),
            ), None

    async def _review_state(
        self,
        state: AgentLoopState,
        task: AgentTask,
        context: AgentExecutionContext,
        *,
        errors: list[dict[str, str]],
        deadline: float,
        cancel_event: asyncio.Event | None,
        proposed_finish: dict[str, Any] | None = None,
    ) -> WorkflowReview | None:
        previous_review = state.critic_review
        previous_review_status = state.critic_review_status
        state.critic_review_status = CriticReviewStatus.NOT_REVIEWED
        state.critic_review = None
        state.critic_error_code = None
        remaining = max(0.0, deadline - time.monotonic())
        expected_critic_ms = _recent_agent_duration_ms(state, self.critic_agent.name)
        if expected_critic_ms is not None and remaining * 1000 < (expected_critic_ms * 1.25 + 250):
            state.critic_review_status = CriticReviewStatus.REVIEW_FAILED
            state.critic_error_code = "insufficient_deadline_budget"
            state.critic_findings = [
                "Critic review was not started because the remaining Loop deadline is below its recent call duration."
            ]
            self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
            self._event(
                state, AgentLoopEventType.CRITIC_COMPLETED, self.critic_agent.name,
                "timed_out", state.critic_findings[0], error_code="insufficient_deadline_budget",
            )
            state.agent_invocation_records.append(self._failed_agent_invocation(
                task,
                self.critic_agent.name,
                time.perf_counter(),
                state.critic_error_code,
            ))
            return None
        review_instruction = (
            "Review current workflow evidence against planning_context and review_guidance. This is an incremental "
            "Agent Loop, so a valid intermediate action does not require later actions to have run. Reject "
            "unsupported claims, invalid source mappings, or missing evidence required for the current stage. "
            "Return exactly the WorkflowReview structured object. The boolean accepted field is required and must "
            "always be present. Set it true only when evidence passes the current-stage checks. Return concise, "
            "actionable findings for the next Super Agent decision."
        )
        self._event(
            state, AgentLoopEventType.CRITIC_STARTED, self.critic_agent.name,
            "running", "Reviewing the latest execution evidence.",
        )
        started = time.perf_counter()
        safe_results = [_critic_execution(item) for item in state.execution_results[-4:]]
        if proposed_finish is not None:
            if previous_review is not None:
                safe_results.append({
                    "actor": "workflow_critic_agent",
                    "action": "review",
                    "status": previous_review_status.value,
                    "summary": "A previous Critic review was completed for the current execution evidence.",
                    "result": previous_review.model_dump(mode="json"),
                })
            safe_results.append({
                "actor": "super_agent",
                "action": "finish",
                "summary": "Super Agent proposed a final result.",
                "result": _safe_data(proposed_finish),
            })
        try:
            execution = await _await_controlled(
                self.critic_agent.run(
                    {
                        "instruction": review_instruction,
                        "planning_context": _critic_planning_context(task.context),
                        "review_guidance": _bounded_text(task.critic_guidance, 2_000),
                        "child_results": safe_results,
                        "failures": errors[-8:],
                        "tool_invocations": [
                            {
                                key: record.get(key)
                                for key in ("invocation_id", "name", "origin", "status", "error_code", "is_mock")
                            }
                            for record in state.tool_call_records[-12:]
                        ],
                    },
                    replace(
                        context,
                        loop_iteration=state.current_iteration,
                        loop_remaining_seconds=max(0.001, deadline - time.monotonic()),
                    ),
                ),
                max(0.001, deadline - time.monotonic()),
                cancel_event,
            )
            review: WorkflowReview = execution.output  # type: ignore[assignment]
            review.checked_tool_invocations = [
                item["invocation_id"] for item in state.tool_call_records
                if item.get("status") == "succeeded" and "invocation_id" in item
            ][-64:]
            state.agent_invocation_records.append(AgentInvocationRecord(
                agent_name=self.critic_agent.name,
                status="succeeded",
                request_id=task.request_id,
                correlation_id=task.correlation_id,
                duration_ms=execution.duration_ms,
                provider_name=execution.provider_name,
                model_name=execution.model_name,
                provider_attempts=execution.attempts,
                is_mock=execution.is_mock,
                loaded_skills=[
                    {"name": skill.metadata.name, "version": skill.metadata.version}
                    for skill in execution.skills
                ],
            ))
            state.critic_findings = [_bounded_text(item, 500) for item in review.findings[:8]]
            state.critic_review = review
            state.critic_review_status = (
                CriticReviewStatus.APPROVED if review.accepted else CriticReviewStatus.REJECTED
            )
            self._event(
                state, AgentLoopEventType.CRITIC_COMPLETED, self.critic_agent.name,
                "accepted" if review.accepted else "rejected",
                "Evidence accepted." if review.accepted else "; ".join(state.critic_findings) or "Evidence was rejected.",
            )
            return review
        except _LoopCancelled:
            state.critic_review_status = CriticReviewStatus.REVIEW_FAILED
            state.critic_error_code = "loop_cancelled"
            self._terminate(state, AgentLoopStatus.CANCELLED, AgentLoopTerminalReason.CANCELLED)
        except asyncio.TimeoutError:
            state.critic_review_status = CriticReviewStatus.REVIEW_FAILED
            state.critic_error_code = "loop_deadline_exceeded"
            state.critic_findings = [
                "Workflow Critic review did not complete before the Loop deadline. The candidate cannot be approved."
            ]
            self._event(
                state, AgentLoopEventType.CRITIC_COMPLETED, self.critic_agent.name,
                "timed_out", state.critic_findings[0], error_code=state.critic_error_code,
            )
            state.agent_invocation_records.append(self._failed_agent_invocation(
                task,
                self.critic_agent.name,
                started,
                state.critic_error_code,
                provider_name=self.provider_name,
                model_name=getattr(self.critic_agent.provider, "model", None),
            ))
            self._terminate(state, AgentLoopStatus.TIMED_OUT, AgentLoopTerminalReason.TIMEOUT)
        except ProviderError as error:
            state.critic_review_status = CriticReviewStatus.REVIEW_FAILED
            state.critic_error_code = error.code.value
            logger.error(
                "workflow_critic_provider_failed",
                extra={
                    "agent_name": self.critic_agent.name,
                    "request_stage": "critic_structured_review",
                    "provider_name": error.provider,
                    "model_name": getattr(self.critic_agent.provider, "model", None),
                    "exception_type": type(error).__name__,
                    "error_code": error.code.value,
                    "http_status": error.status_code,
                    "retry_attempts": error.attempt_count,
                    "duration_ms": error.elapsed_ms,
                    "safe_error_message": error.message[:300],
                    "loop_iteration": state.current_iteration,
                    "loop_remaining_seconds": max(0.0, deadline - time.monotonic()),
                    "request_id": task.request_id,
                    "correlation_id": task.correlation_id,
                },
            )
            state.critic_findings = [
                "Workflow Critic could not produce a valid structured review "
                f"({error.code.value}) after {error.attempt_count} attempt(s). The candidate cannot be approved."
            ]
            state.agent_invocation_records.append(self._failed_agent_invocation(
                task,
                self.critic_agent.name,
                started,
                error.code.value,
                provider_name=error.provider,
                model_name=getattr(self.critic_agent.provider, "model", None),
                provider_attempts=error.attempt_count,
            ))
            self._event(
                state, AgentLoopEventType.CRITIC_COMPLETED, self.critic_agent.name,
                "failed", state.critic_findings[0], error_code=error.code.value,
            )
        except Exception:
            state.critic_review_status = CriticReviewStatus.REVIEW_FAILED
            state.critic_error_code = "critic_failed"
            logger.error(
                "Workflow Critic failed",
                extra={
                    "correlation_id": task.correlation_id,
                    "error_code": "critic_failed",
                    "exception_type": "unexpected_critic_error",
                },
            )
            state.critic_findings = ["Critic execution failed; the result cannot be approved."]
            state.agent_invocation_records.append(
                self._failed_agent_invocation(task, self.critic_agent.name, started, "critic_failed")
            )
            self._event(
                state, AgentLoopEventType.CRITIC_COMPLETED, self.critic_agent.name,
                "failed", state.critic_findings[0], error_code="critic_failed",
            )
        return None

    def _decision_context(
        self,
        state: AgentLoopState,
        available_tools: list[dict[str, Any]],
        available_agents: list[str],
    ) -> dict[str, Any]:
        compact = {
            "loop_id": state.loop_id,
            "iteration": state.current_iteration,
            "remaining_iterations": state.max_iterations - state.current_iteration,
            "status": state.status.value,
            "current_context": _safe_decision_context(state.current_context),
            "recent_execution_results": [
                self._decision_execution(item) for item in state.execution_results[-4:]
            ],
            "critic_findings": state.critic_findings[-8:],
            "critic_review_status": state.critic_review_status.value,
            "critic_review": state.critic_review.model_dump(mode="json") if state.critic_review else None,
            "critic_error_code": state.critic_error_code,
            "available_tool_names": [item["name"] for item in available_tools[:20]],
            "available_agent_names": available_agents[:10],
            "required_agent_names": sorted(state.current_context.get("required_agent_names", [])),
            "required_agents_missing": sorted(state.current_context.get("required_agents_missing", [])),
            "required_tool_names": sorted(state.current_context.get("required_tool_names", [])),
            "required_tool_after_agent_names": sorted(state.current_context.get("required_tool_after_agent_names", [])),
            "required_tools_missing": sorted(state.current_context.get("required_tools_missing", [])),
        }
        encoded = json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(encoded) <= self.MAX_STATE_CONTEXT_CHARS:
            return compact
        return {
            "bounded_state_summary": encoded[: self.MAX_STATE_CONTEXT_CHARS],
            "state_truncated": True,
            "critic_review_status": compact["critic_review_status"],
            "critic_review": compact["critic_review"],
            "critic_error_code": compact["critic_error_code"],
            "available_tool_names": compact["available_tool_names"],
            "available_agent_names": compact["available_agent_names"],
        }

    @staticmethod
    def _decision_execution(item: AgentLoopExecution) -> dict[str, Any]:
        result = _safe_data(item.result)
        if (
            item.actor == "discovery_agent"
            and isinstance(result, dict)
            and "provider_places" in result
            and "selected_places" in result
        ):
            provider_places = result.get("provider_places", [])
            selected_places = result.get("selected_places", [])
            result = {
                "topics": result.get("topics", []),
                "provider_place_count": len(provider_places) if isinstance(provider_places, list) else 0,
                "unselected_place_count": max(
                    0,
                    len(provider_places) - len(selected_places),
                ) if isinstance(provider_places, list) and isinstance(selected_places, list) else 0,
                "selected_places": [
                    {
                        "place_id": place.get("place_id"),
                        "name": place.get("name"),
                        "category": place.get("category"),
                    }
                    for place in selected_places[:20]
                    if isinstance(place, dict)
                ] if isinstance(selected_places, list) else [],
                "selected_place_ids": [
                    place.get("place_id") for place in selected_places[:20]
                    if isinstance(place, dict) and isinstance(place.get("place_id"), str)
                ] if isinstance(selected_places, list) else [],
                "required_place_ids_found": result.get("required_place_ids_found", [])[:20],
                "provider_name": result.get("provider_name"),
                "is_mock": result.get("is_mock", False),
            }
        elif item.actor == "route_agent" and isinstance(result, dict):
            result = {
                "days": result.get("days", []),
                "route_evidence": result.get("route_evidence", []),
                "route_legs": result.get("route_legs", []),
                "place_ids": result.get("place_ids", [])[:20],
                "route_leg_count": result.get("route_leg_count", 0),
                "is_mock": result.get("is_mock", False),
                "unsupported_transport": result.get("unsupported_transport", False),
            }
        if isinstance(result, dict):
            result = {
                **result,
                **{
                    field: result[field][:12]
                    for field in ("provider_places", "selected_places")
                    if isinstance(result.get(field), list)
                },
            }
        return {
            "iteration": item.iteration,
            "actor": item.actor,
            "action": item.action.value,
            "tool_name": item.tool_name,
            "status": item.status,
            "summary": item.summary[:500],
            "error_code": item.error_code,
            "is_mock": item.is_mock,
            "result": result,
        }

    @staticmethod
    def _action_signature(state: AgentLoopState, decision: SuperAgentDecision) -> str:
        relevant_state = {
            "context": state.current_context,
            "critic_findings": state.critic_findings,
        }
        payload = {
            "action": decision.action.value,
            "name": decision.tool_name or decision.agent_name,
            "arguments": decision.arguments,
            "state": relevant_state,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @staticmethod
    def _append_result(state: AgentLoopState, result: AgentLoopExecution) -> None:
        state.execution_results.append(result)
        if len(state.execution_results) > 32:
            del state.execution_results[:-32]

    def _new_tool_records(self, previous_ids: set[str], correlation_id: str) -> list[dict[str, Any]]:
        return [
            item.model_dump(mode="json") for item in self.registry.execution_records
            if item.correlation_id == correlation_id and item.invocation_id not in previous_ids
        ]

    def _record_child_tool_events(
        self,
        state: AgentLoopState,
        agent_name: str,
        records: list[ToolExecutionRecord],
    ) -> None:
        completed_at = datetime.now(timezone.utc)
        for record in records:
            started_at = completed_at - timedelta(milliseconds=record.duration_ms)
            self._event(
                state, AgentLoopEventType.TOOL_STARTED, agent_name, "running",
                f"Tool Registry executed {record.name}.",
                tool_name=record.name, timestamp=started_at,
            )
            self._event(
                state, AgentLoopEventType.TOOL_COMPLETED, agent_name, record.status,
                f"Tool {record.name} {record.status}.",
                tool_name=record.name,
                error_code=record.error_code.value if record.error_code else None,
                timestamp=completed_at,
            )

    def _event(
        self,
        state: AgentLoopState,
        event_type: AgentLoopEventType,
        actor: str,
        status: str,
        summary: str,
        *,
        tool_name: str | None = None,
        agent_name: str | None = None,
        error_code: str | None = None,
        timestamp: datetime | None = None,
    ) -> None:
        state.events.append(AgentLoopTraceEvent(
            event_id=str(uuid4()),
            loop_id=state.loop_id,
            iteration=state.current_iteration,
            event_type=event_type,
            actor=actor,
            timestamp=timestamp or datetime.now(timezone.utc),
            status=status,
            summary=_bounded_text(summary, 500),
            tool_name=tool_name,
            agent_name=agent_name,
            error_code=error_code,
        ))
        if len(state.events) > self.MAX_TRACE_EVENTS:
            del state.events[:-self.MAX_TRACE_EVENTS]

    def _terminate(
        self,
        state: AgentLoopState,
        status: AgentLoopStatus,
        reason: AgentLoopTerminalReason,
    ) -> None:
        if state.status != AgentLoopStatus.RUNNING:
            return
        state.status = status
        state.terminal_reason = reason
        state.completed_at = datetime.now(timezone.utc)
        event_type = {
            AgentLoopStatus.SUCCEEDED: AgentLoopEventType.LOOP_COMPLETED,
            AgentLoopStatus.CANCELLED: AgentLoopEventType.LOOP_CANCELLED,
            AgentLoopStatus.FAILED: AgentLoopEventType.LOOP_FAILED,
            AgentLoopStatus.TIMED_OUT: AgentLoopEventType.LOOP_FAILED,
            AgentLoopStatus.MAX_ITERATIONS: AgentLoopEventType.LOOP_FAILED,
        }[status]
        self._event(
            state, event_type, "super_agent", status.value,
            f"Loop terminated: {reason.value}.", error_code=None if status == AgentLoopStatus.SUCCEEDED else reason.value,
        )

    @staticmethod
    def _is_cancelled(cancel_event: asyncio.Event | None) -> bool:
        return bool(cancel_event and cancel_event.is_set())

    @staticmethod
    def _failed_agent_invocation(
        task: AgentTask,
        name: str,
        started: float,
        error_code: str,
        *,
        provider_name: str = "unknown",
        model_name: str | None = None,
        provider_attempts: int = 0,
    ) -> AgentInvocationRecord:
        return AgentInvocationRecord(
            agent_name=name,
            status="timed_out" if error_code in {"agent_timeout", "timeout"} else "failed",
            request_id=task.request_id,
            correlation_id=task.correlation_id,
            duration_ms=max(0, (time.perf_counter() - started) * 1000),
            provider_name=provider_name,
            model_name=model_name,
            provider_attempts=provider_attempts,
            error_code=error_code,
        )

    def _failure_invocation(
        self,
        state: AgentLoopState,
        task: AgentTask,
        name: str,
        status: str,
        error_code: str,
        started: float,
        *,
        provider_attempts: int = 0,
        elapsed_ms: float | None = None,
        model_name: str | None = None,
    ) -> None:
        invocation = AgentInvocationRecord(
            agent_name=name,
            status=(
                "timed_out"
                if error_code == ErrorCode.PROVIDER_TIMEOUT.value
                else status
            ),  # type: ignore[arg-type]
            request_id=task.request_id,
            correlation_id=task.correlation_id,
            duration_ms=max(0, elapsed_ms if elapsed_ms is not None else (time.perf_counter() - started) * 1000),
            provider_name=self.provider_name,
            model_name=model_name,
            provider_attempts=provider_attempts,
            error_code=error_code,
        )
        state.agent_invocation_records.append(invocation)

    @staticmethod
    def _workflow_record(
        task: AgentTask,
        state: AgentLoopState,
        review: WorkflowReview | None,
        children: list[AgentResult],
        errors: list[dict[str, str]],
    ) -> WorkflowTaskRecord:
        summary = ""
        if state.final_result:
            summary = _bounded_text(str(state.final_result.get("summary", "Super Agent task completed.")), 1_200)
        elif state.execution_results:
            summary = state.execution_results[-1].summary
        all_errors = list(errors)
        all_errors.extend(
            {"agent_name": item.actor, "error_code": item.error_code}
            for item in state.execution_results
            if item.error_code and not any(
                existing.get("error_code") == item.error_code
                and existing.get("agent_name") == item.actor
                for existing in all_errors
            )
        )
        status = {
            AgentLoopStatus.SUCCEEDED: TaskStatus.SUCCEEDED,
            AgentLoopStatus.FAILED: TaskStatus.FAILED,
            AgentLoopStatus.CANCELLED: TaskStatus.CANCELLED,
            AgentLoopStatus.TIMED_OUT: TaskStatus.TIMED_OUT,
            AgentLoopStatus.MAX_ITERATIONS: TaskStatus.MAX_ITERATIONS,
            AgentLoopStatus.RUNNING: TaskStatus.FAILED,
        }[state.status]
        return WorkflowTaskRecord(
            task_id=task.task_id,
            request_id=task.request_id,
            correlation_id=task.correlation_id,
            status=status,
            created_at=state.started_at,
            updated_at=state.completed_at or datetime.now(timezone.utc),
            agent_invocations=state.agent_invocation_records,
            tool_invocations=state.tool_call_records,
            child_results=children,
            review=review,
            errors=all_errors,
            summary=summary,
            loop_state=state,
        )


async def _await_controlled(
    awaitable: Awaitable[Any],
    timeout_seconds: float,
    cancel_event: asyncio.Event | None,
) -> Any:
    """Wait for an operation, bounded timeout, or explicit execution cancellation."""
    operation = asyncio.ensure_future(awaitable)
    if cancel_event is None:
        return await asyncio.wait_for(operation, timeout=timeout_seconds)
    cancellation = asyncio.create_task(cancel_event.wait())
    done, _ = await asyncio.wait(
        {operation, cancellation},
        timeout=timeout_seconds,
        return_when=asyncio.FIRST_COMPLETED,
    )
    if cancellation in done and cancel_event.is_set():
        operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
        raise _LoopCancelled
    cancellation.cancel()
    await asyncio.gather(cancellation, return_exceptions=True)
    if operation not in done:
        operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
        raise asyncio.TimeoutError
    return operation.result()


def _bounded_text(value: str, maximum: int) -> str:
    text = value.strip()
    return text if len(text) <= maximum else text[: maximum - 1] + "…"


def _safe_exception_text(error: Exception) -> str:
    """Return a short diagnostic while redacting credentials echoed by libraries."""
    text = str(error)
    text = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", text)
    text = re.sub(
        r"(?i)(api[-_ ]?key|authorization|access[-_ ]?token|secret)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        text,
    )
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "[REDACTED]", text)
    return _bounded_text(text or type(error).__name__, 500)


def _recent_agent_duration_ms(state: AgentLoopState, agent_name: str) -> float | None:
    """Estimate the next call from recent completed invocations of the same Agent."""
    durations = [
        item.duration_ms
        for item in state.agent_invocation_records
        if item.agent_name == agent_name and item.duration_ms > 0
    ][-3:]
    if not durations:
        return None
    ordered = sorted(durations)
    return ordered[len(ordered) // 2]


def _safe_decision_context(value: dict[str, Any]) -> dict[str, Any]:
    """Omit the latest observation because it is already present in execution results."""
    return _safe_data({key: item for key, item in value.items() if key != "last_observation"})


def _critic_planning_context(value: dict[str, Any]) -> dict[str, Any]:
    """Keep only structured user constraints and approved topic contracts for Critic."""
    if "travel_request" not in value:
        return _safe_data(value)
    return _safe_data({
        "travel_request": value.get("travel_request"),
        "available_search_topics": value.get("available_search_topics", []),
        "daily_stop_cap": value.get("daily_stop_cap"),
        "route_provider_support": value.get("route_provider_support"),
    })


def _critic_execution(item: AgentLoopExecution) -> dict[str, Any]:
    """Pass the current stage's auditable evidence without duplicate POI payloads."""
    result = item.result
    if item.actor == "discovery_agent":
        provider_places = result.get("provider_places", [])
        selected_places = result.get("selected_places", [])
        provider_evidence = [
            {
                key: place.get(key)
                for key in ("place_id", "provider_place_id", "provider_name", "verification_status", "is_mock")
            }
            for place in provider_places[:20]
            if isinstance(place, dict)
        ] if isinstance(provider_places, list) else []
        selected_evidence = [
            {
                key: place.get(key)
                for key in ("place_id", "name", "category")
            }
            for place in selected_places[:20]
            if isinstance(place, dict)
        ] if isinstance(selected_places, list) else []
        return {
            "iteration": item.iteration,
            "actor": item.actor,
            "action": item.action.value,
            "status": item.status,
            "summary": item.summary,
            "error_code": item.error_code,
            "result": {
                "topics": result.get("topics", []),
                "provider_name": result.get("provider_name"),
                "provider_places": provider_evidence,
                "selected_places": selected_evidence,
                "required_place_ids_found": result.get("required_place_ids_found", []),
                "is_mock": result.get("is_mock", False),
            },
        }
    if item.actor == "route_agent":
        return {
            "iteration": item.iteration,
            "actor": item.actor,
            "action": item.action.value,
            "status": item.status,
            "summary": item.summary,
            "error_code": item.error_code,
            "result": {
                "days": result.get("days", []),
                "route_evidence": result.get("route_evidence", []),
                "route_legs": result.get("route_legs", []),
                "place_ids": result.get("place_ids", []),
                "provider_place_ids": result.get("provider_place_ids", []),
                "discovery_selected_place_ids": result.get("discovery_selected_place_ids", []),
                "route_leg_count": result.get("route_leg_count", 0),
                "is_mock": result.get("is_mock", False),
            },
        }
    return {
        "iteration": item.iteration,
        "actor": item.actor,
        "action": item.action.value,
        "status": item.status,
        "summary": item.summary,
        "error_code": item.error_code,
        "result": _safe_data(result),
    }


def _requested_route_place_ids(agent_name: str, arguments: dict[str, Any]) -> list[str]:
    """Extract only the submitted Place IDs for safe Route Agent diagnostics."""
    if agent_name != "route_agent":
        return []
    days = arguments.get("days")
    if not isinstance(days, list):
        return []
    place_ids: list[str] = []
    for day in days:
        if not isinstance(day, dict):
            continue
        stops = day.get("stops", [])
        if not isinstance(stops, list):
            continue
        for stop in stops:
            if not isinstance(stop, dict):
                continue
            place_id = stop.get("place_id")
            if isinstance(place_id, str) and place_id not in place_ids:
                place_ids.append(place_id)
                if len(place_ids) == 100:
                    return place_ids
    return place_ids


def _safe_data(value: Any, *, depth: int = 0) -> Any:
    """Bound structured evidence and remove common credential fields before tracing."""
    if depth >= 7:
        return "[depth limit]"
    if isinstance(value, dict):
        safe: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 32:
                safe["truncated"] = True
                break
            normalized = str(key)
            if any(secret in normalized.casefold() for secret in ("api_key", "apikey", "secret", "password", "token", "authorization")):
                safe[normalized] = "[REDACTED]"
            else:
                safe[normalized] = _safe_data(item, depth=depth + 1)
        return safe
    if isinstance(value, (list, tuple)):
        result = [_safe_data(item, depth=depth + 1) for item in value[:32]]
        if len(value) > 32:
            result.append("[truncated]")
        return result
    if isinstance(value, str):
        return _bounded_text(value, 1_000)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _bounded_text(str(value), 500)
