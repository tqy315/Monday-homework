"""Focused Super Agent Loop tests using an explicitly marked local Mock LLM."""

from __future__ import annotations

import asyncio
from typing import TypeVar

from pydantic import BaseModel

from city_quest.agents.orchestrator import SuperAgentOrchestrator
from city_quest.agents.runtime import AgentActionInputError
from city_quest.agents.schemas import (
    AgentLoopAction,
    AgentLoopChildResult,
    AgentTask,
    SuperAgentDecision,
    TaskStatus,
    WorkflowReview,
)
from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import (
    LLMCallRecord,
    LLMGenerationResult,
    StructuredGenerationRequest,
)
from city_quest.providers.llm.factory import build_llm_provider
from city_quest.runtime import AgentRuntime
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.defaults import build_default_tool_registry
from city_quest.tools.registry import ToolDefinition, ToolExecutionContext, ToolRegistry

ResponseT = TypeVar("ResponseT", bound=BaseModel)


class RecordingMockLLMProvider:
    """Deterministic local Mock that records every structured model request."""

    name = "test_mock_llm"
    is_mock = True

    def __init__(self, decisions: list[dict], *, reject_first_critic: bool = False, delay: float = 0) -> None:
        self.requests: list[StructuredGenerationRequest] = []
        self.decisions = list(decisions)
        self.reject_first_critic = reject_first_critic
        self.delay = delay
        self.critic_count = 0

    async def generate_structured(self, request: StructuredGenerationRequest, response_model: type[ResponseT]):
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if response_model is SuperAgentDecision:
            raw = self.decisions.pop(0)
            output = response_model.model_validate(raw)
        elif response_model is WorkflowReview:
            self.critic_count += 1
            accepted = not (self.reject_first_critic and self.critic_count == 1)
            output = response_model.model_validate({
                "accepted": accepted,
                "findings": [] if accepted else ["The first action needs more evidence."],
                "checked_tool_invocations": [],
            })
        else:
            raise AssertionError(f"Unexpected Mock LLM schema {response_model.__name__}")
        return LLMGenerationResult(
            output=output,
            call=LLMCallRecord(
                provider_name=self.name,
                model_name="explicit-test-double",
                duration_ms=0.1,
                attempts=1,
                status="mock",
                is_mock=True,
            ),
        )


def _task(**changes) -> AgentTask:
    values = {
        "task_id": "task-1",
        "request_id": "request-1",
        "correlation_id": "correlation-1",
        "instruction": "Normalize the user supplied text and review the outcome.",
        "context": {"text": "  one\n two  "},
        "permissions": {"text:normalize"},
        "allowed_tool_names": {"normalize_user_text"},
        "skill_names": ["city_quest_general", "tool_use_safety"],
        "timeout_seconds": 1,
    }
    values.update(changes)
    return AgentTask.model_validate(values)


def _tool_decision() -> dict:
    return {
        "action": "call_tool",
        "tool_name": "normalize_user_text",
        "arguments": {"text": "  one\n two  "},
        "rationale": "Normalize the supplied text through the authorized Tool Registry.",
    }


def test_loop_redecides_with_tool_result_and_critic_findings(caplog) -> None:
    caplog.set_level("INFO")
    provider = RecordingMockLLMProvider(
        [
            _tool_decision(),
            {
                "action": "call_agent", "agent_name": "analysis_agent", "arguments": {},
                "rationale": "Critic requested more evidence, so ask the available analysis Agent.",
            },
            {
                "action": "finish", "rationale": "The reviewed evidence supports completion.",
                "final_result": {"summary": "Text normalized and reviewed."},
            },
        ],
        reject_first_critic=True,
    )
    registry = build_default_tool_registry()
    workflow = SuperAgentOrchestrator(provider=provider, registry=registry, skill_loader=SkillsLoader())

    async def analysis_agent(_arguments, _context):
        return AgentLoopChildResult(
            summary="Analysis confirmed the normalized text.",
            result={"finding": "The normalized value is non-empty."},
            provider_name="explicit_mock_analysis",
            is_mock=True,
        )

    result = asyncio.run(workflow.run(
        _task(allowed_agent_names={"analysis_agent"}),
        agents={"analysis_agent": analysis_agent},
    ))

    assert result.status == TaskStatus.SUCCEEDED
    assert result.loop_state is not None
    assert result.loop_state.status.value == "succeeded"
    assert result.loop_state.critic_review_status.value == "approved"
    assert result.loop_state.critic_review.accepted is True
    assert result.loop_state.terminal_reason.value == "success"
    assert [request.agent_name for request in provider.requests] == [
        "super_agent", "workflow_critic_agent", "super_agent", "workflow_critic_agent",
        "super_agent", "workflow_critic_agent",
    ]
    second_decision = provider.requests[2].context["loop_state"]
    assert second_decision["critic_findings"] == ["The first action needs more evidence."]
    assert second_decision["critic_review_status"] == "rejected"
    assert second_decision["critic_review"]["accepted"] is False
    assert second_decision["recent_execution_results"][0]["result"]["normalized_text"] == "one two"
    assert [item.actor for item in result.loop_state.execution_results] == ["super_agent", "analysis_agent"]
    assert all(item.is_mock for item in result.loop_state.agent_invocation_records)
    assert len(result.tool_invocations) == 1
    assert result.tool_invocations[0]["name"] == "normalize_user_text"
    assert any(event.event_type.value == "loop_completed" for event in result.loop_state.events)
    provider_calls = [
        record for record in caplog.records
        if record.message == "agent_provider_request_completed"
    ]
    assert provider_calls
    assert provider_calls[0].agent_name == "super_agent"
    assert provider_calls[0].loop_iteration == 1
    assert provider_calls[0].local_preparation_ms >= 0
    assert provider_calls[0].input_context_chars > 0


def test_loop_does_not_start_super_agent_when_recent_duration_exceeds_remaining_deadline() -> None:
    class LatencyMockProvider:
        name = "deadline-mock-provider"
        is_mock = True
        model = "latency-test"

        def __init__(self):
            self.super_calls = 0

        async def generate_structured(self, request, response_model):
            if response_model is SuperAgentDecision:
                self.super_calls += 1
                if self.super_calls > 1:
                    raise AssertionError("The deadline guard should skip this decision request.")
                await asyncio.sleep(0.1)
                output = response_model.model_validate({
                    "action": "call_agent",
                    "agent_name": "analysis_agent",
                    "arguments": {},
                    "rationale": "Run the available analysis Agent.",
                })
            elif response_model is WorkflowReview:
                output = response_model.model_validate({
                    "accepted": True,
                    "findings": [],
                    "checked_tool_invocations": [],
                })
            else:
                raise AssertionError(f"Unexpected response model {response_model.__name__}")
            return LLMGenerationResult(
                output=output,
                call=LLMCallRecord(
                    provider_name=self.name,
                    model_name=self.model,
                    duration_ms=100 if response_model is SuperAgentDecision else 1,
                    attempts=1,
                    status="mock",
                    is_mock=True,
                ),
            )

    provider = LatencyMockProvider()
    workflow = SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
        max_iterations=2,
        max_execution_seconds=1,
    )

    async def analysis_agent(_arguments, _context):
        return AgentLoopChildResult(
            summary="Analysis completed.",
            provider_name="deterministic",
            duration_ms=0.1,
            is_mock=True,
        )

    result = asyncio.run(workflow.run(
        _task(timeout_seconds=0.18, allowed_agent_names={"analysis_agent"}, max_iterations=2),
        agents={"analysis_agent": analysis_agent},
    ))

    assert provider.super_calls == 1
    assert result.loop_state.status.value == "timed_out"
    assert result.loop_state.execution_results[-1].error_code == "insufficient_deadline_budget"
    assert "was not started" in result.loop_state.execution_results[-1].summary


def test_loop_stops_at_configured_iteration_limit() -> None:
    provider = RecordingMockLLMProvider([_tool_decision(), _tool_decision()])
    workflow = SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
        max_iterations=2,
    )
    result = asyncio.run(workflow.run(_task(max_iterations=2)))
    assert result.status == TaskStatus.MAX_ITERATIONS
    assert result.loop_state.terminal_reason.value == "max_iterations"
    assert len([request for request in provider.requests if request.agent_name == "super_agent"]) == 2


def test_loop_blocks_repeated_action_after_same_result_and_findings() -> None:
    provider = RecordingMockLLMProvider([_tool_decision(), _tool_decision(), _tool_decision(), {
        "action": "finish", "rationale": "Finish after the repeated action is reported.",
        "final_result": {"summary": "Completed."},
    }])
    workflow = SuperAgentOrchestrator(
        provider=provider, registry=build_default_tool_registry(), skill_loader=SkillsLoader(),
    )
    result = asyncio.run(workflow.run(_task(max_iterations=4)))
    assert result.loop_state is not None
    assert any(item.error_code == "repeated_action" for item in result.loop_state.execution_results)
    assert len(result.tool_invocations) == 2


def test_super_agent_tool_must_be_registered_and_authorized() -> None:
    provider = RecordingMockLLMProvider([{
        "action": "call_tool", "tool_name": "unregistered_python_executor", "arguments": {},
        "rationale": "This tool is deliberately outside the registry view.",
    }, {
        "action": "fail", "failure_reason": "No authorized tool is available.",
        "rationale": "Stop after the rejected request.",
    }])
    registry = build_default_tool_registry()
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider, registry=registry, skill_loader=SkillsLoader(),
    ).run(_task()))
    assert registry.execution_records == []
    assert result.loop_state.execution_results[0].error_code == "permission_denied"
    assert result.status == TaskStatus.FAILED


def test_runtime_and_loop_work_without_map_or_llm_keys(monkeypatch) -> None:
    monkeypatch.delenv("CITYQUEST_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CITYQUEST_AMAP_WEB_SERVICE_KEY", raising=False)
    settings = Settings(_env_file=None, app_env="test", llm_provider="none")
    runtime = AgentRuntime(settings)
    assert runtime.registry.get("normalize_user_text") is not None
    assert runtime.mcp_bridge is None
    assert runtime.provider.name == "none"

    result = asyncio.run(runtime.orchestrator.run(_task()))
    assert result.status == TaskStatus.FAILED
    assert result.loop_state.terminal_reason.value == "provider_not_configured"
    assert result.loop_state.final_result is None


def test_loop_timeout_is_recorded() -> None:
    provider = RecordingMockLLMProvider([_tool_decision()], delay=0.1)
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
    ).run(_task(timeout_seconds=0.01)))
    assert result.status == TaskStatus.TIMED_OUT
    assert result.loop_state.terminal_reason.value == "timeout"
    timeout_invocation = result.loop_state.agent_invocation_records[0]
    assert timeout_invocation.provider_name == provider.name
    assert timeout_invocation.duration_ms > 0


def test_workflow_critic_loop_deadline_is_distinct_from_provider_timeout() -> None:
    class SlowCriticProvider(RecordingMockLLMProvider):
        async def generate_structured(self, request, response_model):
            self.requests.append(request)
            if response_model is WorkflowReview:
                await asyncio.sleep(0.1)
                output = WorkflowReview(accepted=True, findings=[], checked_tool_invocations=[])
            else:
                output = SuperAgentDecision.model_validate(self.decisions.pop(0))
            return LLMGenerationResult(
                output=output,
                call=LLMCallRecord(
                    provider_name=self.name,
                    model_name="slow-critic-test",
                    duration_ms=0.1,
                    attempts=1,
                    status="mock",
                    is_mock=True,
                ),
            )

    provider = SlowCriticProvider([{
        "action": "finish",
        "rationale": "The finish proposal must wait for the Workflow Critic.",
        "final_result": {"summary": "not approved before the deadline"},
    }])
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
    ).run(_task(timeout_seconds=0.03)))

    assert result.status == TaskStatus.TIMED_OUT
    assert result.loop_state.critic_review_status.value == "review_failed"
    assert result.loop_state.critic_error_code == "loop_deadline_exceeded"
    assert result.loop_state.final_result is None


def test_failed_structured_critic_cannot_approve_finish() -> None:
    class InvalidCriticProvider(RecordingMockLLMProvider):
        name = "invalid_critic_provider"
        model = "critic-validation-test"

        async def generate_structured(self, request, response_model):
            self.requests.append(request)
            if response_model is WorkflowReview:
                raise ProviderError(
                    "openai",
                    ErrorCode.INVALID_PROVIDER_RESPONSE,
                    "The LLM response did not match the required schema.",
                    status_code=502,
                    retryable=False,
                    attempt_count=2,
                )
            raw = self.decisions.pop(0)
            output = response_model.model_validate(raw)
            return LLMGenerationResult(
                output=output,
                call=LLMCallRecord(
                    provider_name=self.name,
                    model_name=self.model,
                    duration_ms=0.1,
                    attempts=1,
                    status="mock",
                    is_mock=True,
                ),
            )

    provider = InvalidCriticProvider([
        {
            "action": "finish",
            "rationale": "A finish proposal still requires Critic approval.",
            "final_result": {"summary": "Must not be accepted without Critic output."},
        },
        {
            "action": "fail",
            "failure_reason": "Critic could not return a validated review.",
            "rationale": "Stop when the required review is unavailable.",
        },
    ])
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
    ).run(_task()))

    assert result.status == TaskStatus.FAILED
    assert result.loop_state.final_result is None
    critic = next(item for item in result.agent_invocations if item.agent_name == "workflow_critic_agent")
    assert critic.status == "failed"
    assert critic.error_code == ErrorCode.INVALID_PROVIDER_RESPONSE.value
    assert result.loop_state.critic_review_status.value == "review_failed"
    assert result.loop_state.critic_error_code == ErrorCode.INVALID_PROVIDER_RESPONSE.value
    super_agent_contexts = [
        request.context["loop_state"] for request in provider.requests
        if request.agent_name == "super_agent"
    ]
    assert super_agent_contexts[0]["critic_review_status"] == "not_reviewed"
    assert super_agent_contexts[1]["critic_review_status"] == "review_failed"
    assert super_agent_contexts[1]["critic_error_code"] == ErrorCode.INVALID_PROVIDER_RESPONSE.value
    assert "cannot be approved" in result.loop_state.critic_findings[0]


def test_empty_findings_before_review_are_not_an_approval() -> None:
    provider = RecordingMockLLMProvider([{
        "action": "finish",
        "rationale": "A finish request must be reviewed even with no prior findings.",
        "final_result": {"summary": "reviewed result"},
    }])
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
    ).run(_task()))

    initial_context = provider.requests[0].context["loop_state"]
    assert initial_context["critic_review_status"] == "not_reviewed"
    assert initial_context["critic_findings"] == []
    assert result.status == TaskStatus.SUCCEEDED
    assert result.loop_state.critic_review_status.value == "approved"


def test_critic_timeout_followed_by_finish_still_requires_successful_review() -> None:
    class TimeoutCriticProvider(RecordingMockLLMProvider):
        def __init__(self, decisions):
            super().__init__(decisions)
            self.critic_count = 0

        async def generate_structured(self, request, response_model):
            self.requests.append(request)
            if response_model is WorkflowReview:
                self.critic_count += 1
                raise ProviderError(
                    "openai", ErrorCode.PROVIDER_TIMEOUT, "request timed out",
                    status_code=504, retryable=False, attempt_count=1,
                )
            raw = self.decisions.pop(0)
            output = response_model.model_validate(raw)
            return LLMGenerationResult(
                output=output,
                call=LLMCallRecord(
                    provider_name=self.name,
                    model_name="timeout-test",
                    duration_ms=0.1,
                    attempts=1,
                    status="mock",
                    is_mock=True,
                ),
            )

    provider = TimeoutCriticProvider([
        {
            "action": "finish", "rationale": "Propose a result for review.",
            "final_result": {"summary": "never approved without Critic"},
        },
        {
            "action": "finish", "rationale": "A second finish also requires Critic approval.",
            "final_result": {"summary": "still not approved"},
        },
    ])
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
        max_iterations=2,
    ).run(_task(max_iterations=2)))

    assert result.loop_state.final_result is None
    assert result.loop_state.critic_review_status.value == "review_failed"
    assert result.loop_state.critic_error_code == ErrorCode.PROVIDER_TIMEOUT.value
    assert provider.critic_count == 2


def test_loop_can_be_cancelled_before_requesting_a_decision() -> None:
    provider = RecordingMockLLMProvider([_tool_decision()])
    cancel_event = asyncio.Event()
    cancel_event.set()
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
    ).run(_task(), cancel_event=cancel_event))
    assert result.status == TaskStatus.CANCELLED
    assert result.loop_state.terminal_reason.value == "cancelled"
    assert provider.requests == []


def test_child_agent_failure_is_recorded_and_reviewed_before_next_decision(caplog) -> None:
    provider = RecordingMockLLMProvider([
        {
            "action": "call_agent", "agent_name": "analysis_agent", "arguments": {},
            "rationale": "Request the authorized child Agent to inspect the task.",
        },
        {
            "action": "fail", "failure_reason": "The child Agent failed and no safe recovery remains.",
            "rationale": "Stop after the failed execution was reviewed.",
        },
    ])
    workflow = SuperAgentOrchestrator(
        provider=provider, registry=build_default_tool_registry(), skill_loader=SkillsLoader(),
    )

    async def failing_agent(_arguments, _context):
        raise RuntimeError("mock child failure with Authorization: Bearer secret-token-value")

    result = asyncio.run(workflow.run(
        _task(allowed_agent_names={"analysis_agent"}),
        agents={"analysis_agent": failing_agent},
    ))

    assert result.status == TaskStatus.FAILED
    assert result.loop_state.execution_results[0].error_code == "agent_failed"
    assert [request.agent_name for request in provider.requests] == [
        "super_agent", "workflow_critic_agent", "super_agent",
    ]
    assert any(
        item.agent_name == "workflow_critic_agent"
        for item in result.loop_state.agent_invocation_records
    )
    invocation = next(
        item for item in result.loop_state.agent_invocation_records
        if item.agent_name == "analysis_agent"
    )
    assert invocation.provider_name == provider.name
    log_record = next(record for record in caplog.records if record.message == "Child Agent failed")
    assert log_record.agent_name == "analysis_agent"
    assert log_record.request_stage == "child_agent_execution"
    assert log_record.exception_type == "RuntimeError"
    assert "secret-token-value" not in log_record.safe_error_message
    assert "[REDACTED]" in log_record.safe_error_message


def test_invalid_child_arguments_are_reported_as_rejected_actions(caplog) -> None:
    provider = RecordingMockLLMProvider([
        {
            "action": "call_agent", "agent_name": "discovery_agent",
            "arguments": {"keywords": "长沙 博物馆"},
            "rationale": "Search places matching the user's interest.",
        },
        {
            "action": "fail", "failure_reason": "Discovery arguments need correction.",
            "rationale": "Stop after the invalid arguments are reported for this focused test.",
        },
    ])
    workflow = SuperAgentOrchestrator(
        provider=provider, registry=build_default_tool_registry(), skill_loader=SkillsLoader(),
    )

    async def discovery_agent(_arguments, _context):
        raise AgentActionInputError(
            'Pass Discovery Agent arguments as {"topics": [topic_id, ...]} with one to four topic IDs.'
        )

    result = asyncio.run(workflow.run(
        _task(allowed_agent_names={"discovery_agent"}),
        agents={"discovery_agent": discovery_agent},
    ))

    rejected = result.loop_state.execution_results[0]
    assert rejected.actor == "discovery_agent"
    assert rejected.status == "rejected"
    assert rejected.error_code == "invalid_agent_arguments"
    assert result.tool_invocations == []
    assert all(
        invocation.agent_name != "discovery_agent"
        for invocation in result.loop_state.agent_invocation_records
    )
    decision_after_rejection = next(
        request for request in provider.requests
        if request.agent_name == "super_agent" and "invalid_agent_arguments" in str(request.context)
    )
    assert decision_after_rejection.context is not None
    log_record = next(record for record in caplog.records if record.message == "child_agent_action_rejected")
    assert log_record.agent_name == "discovery_agent"
    assert log_record.request_stage == "child_input_validation"
    assert log_record.loop_iteration == 1
    assert log_record.retry_attempts == 0


def test_provider_error_from_child_tool_keeps_provider_error_category(caplog) -> None:
    class ToolInput(BaseModel):
        query: str

    class ToolOutput(BaseModel):
        result: str

    registry = ToolRegistry()

    async def fail_with_quota(_arguments, _context):
        raise ProviderError(
            "amap_web_service",
            ErrorCode.RATE_LIMITED,
            "AMap account service quota is exhausted.",
            status_code=429,
            retryable=False,
            attempt_count=1,
        )

    registry.register(ToolDefinition(
        name="quota_tool",
        description="A Tool that reports a controlled Provider quota failure.",
        input_schema=ToolInput,
        output_schema=ToolOutput,
        required_permissions=frozenset({"places:search"}),
        execute=fail_with_quota,
    ))
    provider = RecordingMockLLMProvider([{
        "action": "call_agent", "agent_name": "route_agent",
        "arguments": {}, "rationale": "Run the provider backed route step.",
    }, {
        "action": "fail", "failure_reason": "The Provider quota is unavailable.",
        "rationale": "Stop after the Provider error was reviewed.",
    }])
    workflow = SuperAgentOrchestrator(provider=provider, registry=registry, skill_loader=SkillsLoader())

    async def route_agent(_arguments, context):
        await registry.execute(
            "quota_tool",
            {"query": "route"},
            ToolExecutionContext(
                task_id=context.task_id,
                request_id=context.request_id,
                correlation_id=context.correlation_id,
                actor="route_agent",
                permissions={"places:search"},
            ),
        )
        raise AssertionError("The quota Tool should fail before returning.")

    result = asyncio.run(workflow.run(
        _task(
            allowed_agent_names={"route_agent"},
            permissions={"places:search"},
        ),
        agents={"route_agent": route_agent},
    ))

    execution = result.loop_state.execution_results[0]
    assert execution.status == "failed"
    assert execution.error_code == "rate_limited"
    assert "quota is exhausted" in execution.summary
    assert execution.result["provider_failure"] == {
        "provider_name": "amap_web_service",
        "retryable": False,
        "attempts": 1,
    }
    assert result.tool_invocations[0]["error_code"] == "tool_execution_failed"
    invocation = next(item for item in result.loop_state.agent_invocation_records if item.agent_name == "route_agent")
    assert invocation.provider_name == "amap_web_service"
    assert invocation.provider_attempts == 1
    log_record = next(record for record in caplog.records if record.message == "child_agent_tool_failed")
    assert log_record.request_stage == "tool_registry_execution"
    assert log_record.error_code == "rate_limited"
    assert log_record.retryable is False
    assert result.loop_state.terminal_reason.value == "provider_error"
    assert [request.agent_name for request in provider.requests] == [
        "super_agent", "workflow_critic_agent",
    ]


def test_provider_timeout_has_timeout_loop_status() -> None:
    class TimeoutMockLLM:
        name = "test_mock_timeout_llm"

        async def generate_structured(self, _request, _response_model):
            raise ProviderError(
                self.name,
                ErrorCode.PROVIDER_TIMEOUT,
                "Mock timeout.",
                status_code=504,
            )

    provider = TimeoutMockLLM()
    result = asyncio.run(SuperAgentOrchestrator(
        provider=provider,
        registry=build_default_tool_registry(),
        skill_loader=SkillsLoader(),
    ).run(_task()))
    assert result.status == TaskStatus.TIMED_OUT
    assert result.loop_state.terminal_reason.value == "timeout"
    timeout_invocation = result.loop_state.agent_invocation_records[0]
    assert timeout_invocation.provider_name == provider.name
    assert timeout_invocation.duration_ms > 0
    assert result.loop_state.agent_invocation_records[0].error_code == "provider_timeout"
