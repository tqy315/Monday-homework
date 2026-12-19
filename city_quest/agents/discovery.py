"""Discovery Agent and workflow boundary for dynamic nearby-place discovery.

The deterministic :class:`DiscoveryService` owns movement thresholds, cooldowns,
coordinate conversion, caching, de-duplication, and persistence.  This module
only exposes that service through the Tool Registry and asks an LLM provider to
explain and filter the returned candidates.  The Agent cannot invent a place ID
because its output is intersected with the tool result before it is returned.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from city_quest.agents.runtime import AgentExecution, AgentExecutionContext, BaseAgent
from city_quest.core.errors import ProviderError
from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.discovery import DiscoveryCandidate, DiscoveryDecision, DiscoveryStatus
from city_quest.services.discovery import DiscoveryService
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.registry import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionResult,
    ToolRegistry,
)
from city_quest.providers.llm.base import LLMProvider


class DiscoveryToolInput(BaseModel):
    """Validated location and search policy passed to the deterministic service."""

    model_config = ConfigDict(extra="forbid")

    exploration_id: str = Field(min_length=1, max_length=128)
    current: GeoPoint
    position_source: str = Field(min_length=1, max_length=30)
    categories: list[str] = Field(default_factory=list, max_length=20)
    keywords: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=100)
    force: bool = False


class DiscoveryToolOutput(BaseModel):
    """Tool result containing the trigger decision and persisted candidates."""

    decision: DiscoveryDecision
    candidates: list[DiscoveryCandidate] = Field(max_length=20)
    is_mock: bool = False


class DiscoveryAgentInput(BaseModel):
    """Evidence supplied to the Agent after deterministic discovery."""

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=4_000)
    candidates: list[DiscoveryCandidate] = Field(max_length=20)


class DiscoveryAgentOutput(BaseModel):
    """Structured explanation and candidate IDs selected by the Agent."""

    model_config = ConfigDict(extra="forbid")

    selected_place_ids: list[str] = Field(default_factory=list, max_length=20)
    explanations: dict[str, str] = Field(default_factory=dict, max_length=20)
    summary: str = Field(min_length=1, max_length=2_000)


class DiscoveryAgent(BaseAgent[DiscoveryAgentInput, DiscoveryAgentOutput]):
    """Explain and filter real tool candidates without performing spatial work."""

    def __init__(self, provider: LLMProvider, skill_loader: SkillsLoader) -> None:
        super().__init__(
            name="discovery_agent",
            role="Explain nearby place candidates and select only useful candidates from the supplied evidence.",
            input_schema=DiscoveryAgentInput,
            output_schema=DiscoveryAgentOutput,
            provider=provider,
            skill_loader=skill_loader,
            skill_names=("city_quest_general", "discovery_agent"),
        )

    async def analyze(
        self,
        candidates: list[DiscoveryCandidate],
        context: AgentExecutionContext,
        *,
        instruction: str,
    ) -> AgentExecution:
        """Run the structured provider and discard IDs absent from tool evidence."""
        execution = await self.run(
            {"instruction": instruction, "candidates": candidates},
            context,
        )
        output: DiscoveryAgentOutput = execution.output  # type: ignore[assignment]
        known_ids = {candidate.place_id for candidate in candidates}
        valid_ids = [place_id for place_id in output.selected_place_ids if place_id in known_ids]
        valid_explanations = {
            place_id: explanation
            for place_id, explanation in output.explanations.items()
            if place_id in known_ids
        }
        if valid_ids != output.selected_place_ids or valid_explanations != output.explanations:
            output = output.model_copy(update={
                "selected_place_ids": valid_ids,
                "explanations": valid_explanations,
            })
            execution = AgentExecution(
                output=output,
                provider_name=execution.provider_name,
                model_name=execution.model_name,
                duration_ms=execution.duration_ms,
                attempts=execution.attempts,
                is_mock=execution.is_mock,
                skills=execution.skills,
            )
        return execution


def build_discovery_tool(service: DiscoveryService) -> ToolDefinition:
    """Create one registry definition bound to a DiscoveryService instance."""

    async def execute(arguments: DiscoveryToolInput, _context: ToolExecutionContext) -> DiscoveryToolOutput:
        decision, candidates = await service.discover(
            arguments.exploration_id,
            arguments.current,
            position_source=arguments.position_source,
            categories=arguments.categories,
            keywords=arguments.keywords,
            city=arguments.city,
            force=arguments.force,
            request_id=_context.request_id,
            correlation_id=_context.correlation_id,
        )
        return DiscoveryToolOutput(
            decision=decision,
            candidates=candidates,
            is_mock=any(candidate.is_mock for candidate in candidates),
        )

    return ToolDefinition(
        name="discover_nearby_places",
        description="Search and persist nearby places after deterministic movement and cooldown checks.",
        input_schema=DiscoveryToolInput,
        output_schema=DiscoveryToolOutput,
        required_permissions=frozenset({"places:discover"}),
        execute=execute,
        timeout_seconds=15.0,
        origin="local",
    )


class DiscoveryWorkflow:
    """Execute registry discovery first, then route evidence to Discovery Agent."""

    def __init__(
        self,
        *,
        service: DiscoveryService,
        provider: LLMProvider,
        skill_loader: SkillsLoader,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.registry = registry or ToolRegistry()
        if self.registry.get("discover_nearby_places") is None:
            self.registry.register(build_discovery_tool(service))
        self.agent = DiscoveryAgent(provider, skill_loader)

    async def run(
        self,
        raw_input: dict[str, Any],
        context: AgentExecutionContext,
    ) -> tuple[DiscoveryToolOutput, AgentExecution, ToolExecutionResult]:
        """Call only the registered Tool, then ask the Agent to filter its output."""
        tool_result = await self.registry.execute(
            "discover_nearby_places",
            raw_input,
            ToolExecutionContext(
                task_id=context.task_id,
                request_id=context.request_id,
                correlation_id=context.correlation_id,
                actor=self.agent.name,
                permissions=set(context.permissions),
            ),
        )
        tool_output: DiscoveryToolOutput = tool_result.output  # type: ignore[assignment]
        execution = await self.agent.analyze(
            tool_output.candidates,
            context,
            instruction="Explain the nearby candidates and select places that match the user's exploration intent.",
        )
        return tool_output, execution, tool_result
