"""Real MCP stdio client/server discovery, schema validation, and invocation."""

from __future__ import annotations

import asyncio
from typing import TypeVar

import pytest
from pydantic import BaseModel

from city_quest.agents.orchestrator import SuperAgentOrchestrator
from city_quest.agents.schemas import AgentLoopAction, AgentTask, SuperAgentDecision, WorkflowReview
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.core.config import Settings
from city_quest.skills.loader import SkillsLoader
from city_quest.mcp.client import MCPToolBridge
from city_quest.providers.contracts import LLMCallRecord, LLMGenerationResult, StructuredGenerationRequest
from city_quest.tools.registry import ToolExecutionContext, ToolExecutionError, ToolRegistry

ResponseT = TypeVar("ResponseT", bound=BaseModel)


def _provider_readiness_test_env() -> dict[str, str]:
    """Make MCP readiness results independent of the developer's project .env."""
    return {
        "CITYQUEST_PLACES_PROVIDER": "none",
        "CITYQUEST_ROUTING_PROVIDER": "none",
        "CITYQUEST_LLM_PROVIDER": "none",
        "CITYQUEST_KNOWLEDGE_PROVIDER": "none",
    }


class MCPCallingMockProvider:
    """Explicit local test model that plans only the requested discovered MCP tool."""

    name = "test_mock_mcp_planner"

    async def generate_structured(
        self,
        request: StructuredGenerationRequest,
        response_model: type[ResponseT],
    ) -> LLMGenerationResult[ResponseT]:
        if response_model is SuperAgentDecision:
            if not hasattr(self, "called_tool"):
                self.called_tool = True
                output = response_model.model_validate({
                    "action": AgentLoopAction.CALL_TOOL,
                    "tool_name": "mcp.city_quest_local.get_provider_readiness",
                    "arguments": {"capability": request.context["context"]["capability"]},
                    "rationale": "Use the discovered MCP readiness capability.",
                })
            else:
                output = response_model.model_validate({
                    "action": AgentLoopAction.FINISH,
                    "final_result": {"summary": "Provider readiness was checked."},
                    "rationale": "The MCP result answers the task.",
                })
        else:
            output = response_model.model_validate({
                "accepted": True,
                "findings": [],
                "checked_tool_invocations": [],
            })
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


def test_mcp_stdio_server_is_discovered_and_called_through_registry() -> None:
    async def scenario() -> None:
        registry = ToolRegistry()
        bridge = MCPToolBridge(registry=registry, server_env=_provider_readiness_test_env())
        try:
            names = await bridge.open()
            tool_name = "mcp.city_quest_local.get_provider_readiness"
            assert tool_name in names
            definition = registry.get(tool_name)
            assert definition is not None
            assert definition.origin == "mcp"
            assert definition.input_schema.model_json_schema()["properties"].keys() == {"capability"}

            context = ToolExecutionContext(
                task_id="mcp-task",
                request_id="mcp-request",
                correlation_id="mcp-correlation",
                actor="test-agent",
                permissions={"mcp:city_quest_local:get_provider_readiness"},
            )
            result = await registry.execute(tool_name, {"capability": "places"}, context)
            assert result.record.origin == "mcp"
            assert result.record.status == "succeeded"
            assert result.output.payload == {
                "capability": "places",
                "provider": "none",
                "configured": False,
                "status": "provider_not_configured",
                "is_mock": False,
            }
        finally:
            await bridge.close()
        assert registry.get("mcp.city_quest_local.get_provider_readiness") is None

    asyncio.run(scenario())


def test_mcp_remote_tool_requires_its_scoped_permission() -> None:
    async def scenario() -> None:
        registry = ToolRegistry()
        bridge = MCPToolBridge(registry=registry, server_env=_provider_readiness_test_env())
        try:
            await bridge.open()
            with pytest.raises(ToolExecutionError) as error:
                await registry.execute(
                    "mcp.city_quest_local.get_provider_readiness",
                    {"capability": "places"},
                    ToolExecutionContext(
                        task_id="task",
                        request_id="request",
                        correlation_id="correlation",
                        actor="agent",
                        permissions=set(),
                    ),
                )
            assert error.value.code.value == "permission_denied"
            assert error.value.record.origin == "mcp"
        finally:
            await bridge.close()

    asyncio.run(scenario())


def test_super_agent_executes_discovered_mcp_tool_over_real_protocol() -> None:
    async def scenario() -> None:
        registry = ToolRegistry()
        bridge = MCPToolBridge(registry=registry, server_env=_provider_readiness_test_env())
        try:
            await bridge.open()
            workflow = SuperAgentOrchestrator(
                provider=MCPCallingMockProvider(),
                registry=registry,
                skill_loader=SkillsLoader(),
            )
            result = await workflow.run(AgentTask(
                task_id="mcp-workflow-task",
                request_id="mcp-workflow-request",
                correlation_id="mcp-workflow-correlation",
                instruction="Check whether the places provider is configured.",
                context={"capability": "places"},
                permissions={"mcp:city_quest_local:get_provider_readiness"},
                allowed_tool_names={"mcp.city_quest_local.get_provider_readiness"},
                skill_names=["city_quest_general", "tool_use_safety"],
            ))
            assert result.status.value == "succeeded"
            assert result.loop_state.execution_results[0].result["payload"]["status"] == "provider_not_configured"
            assert result.tool_invocations[0]["origin"] == "mcp"
            assert result.tool_invocations[0]["status"] == "succeeded"
        finally:
            await bridge.close()

    asyncio.run(scenario())


def test_invalid_mcp_provider_capability_returns_protocol_error() -> None:
    async def scenario() -> None:
        registry = ToolRegistry()
        bridge = MCPToolBridge(registry=registry, server_env=_provider_readiness_test_env())
        try:
            await bridge.open()
            with pytest.raises(ToolExecutionError) as error:
                await registry.execute(
                    "mcp.city_quest_local.get_provider_readiness",
                    {"capability": "unknown"},
                    ToolExecutionContext(
                        task_id="task",
                        request_id="request",
                        correlation_id="correlation",
                        actor="agent",
                        permissions={"mcp:city_quest_local:get_provider_readiness"},
                    ),
                )
            assert error.value.code.value == "tool_execution_failed"
        finally:
            await bridge.close()

    asyncio.run(scenario())
