"""Reusable tool-calling child Agent and constraint-focused workflow Critic."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from city_quest.agents.runtime import AgentExecution, AgentExecutionContext, BaseAgent
from city_quest.agents.schemas import (
    AgentLoopState,
    AgentTask,
    SuperAgentDecision,
    WorkflowReview,
)
from city_quest.providers.llm.base import LLMProvider
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.registry import ToolRegistry


class ToolAgentInput(BaseModel):
    """Bounded state and authorized capabilities visible to the Super Agent."""

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=4_000)
    context: dict[str, Any] = Field(default_factory=dict)
    loop_state: dict[str, Any] = Field(default_factory=dict)
    available_tools: list[dict[str, Any]] = Field(default_factory=list)
    available_agents: list[str] = Field(default_factory=list)


class CriticInput(BaseModel):
    """Concrete workflow evidence checked by the Critic Agent."""

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=4_000)
    planning_context: dict[str, Any] = Field(default_factory=dict)
    review_guidance: str = Field(default="", max_length=2_000)
    child_results: list[dict[str, Any]] = Field(default_factory=list)
    failures: list[dict[str, str]] = Field(default_factory=list)
    tool_invocations: list[dict[str, Any]] = Field(default_factory=list)


class ToolCallingAgent(BaseAgent[ToolAgentInput, SuperAgentDecision]):
    """Ask the LLM for exactly one next action for the bounded Super Agent Loop."""

    def __init__(
        self,
        provider: LLMProvider,
        skill_loader: SkillsLoader,
        registry: ToolRegistry,
    ) -> None:
        super().__init__(
            name="super_agent",
            role=(
                "Choose one next action from the supplied state and evidence. "
                "Read critic_review_status explicitly. not_reviewed means no review decision exists, "
                "and review_failed means no review decision was produced. Neither status permits finish. "
                "An empty critic_findings list never means approved. You may call one listed Agent, call "
                "one authorized Tool, finish only when critic_review_status is approved for the current "
                "evidence, or fail with a reason."
            ),
            input_schema=ToolAgentInput,
            output_schema=SuperAgentDecision,
            provider=provider,
            skill_loader=skill_loader,
            skill_names=("city_quest_general", "tool_use_safety"),
        )
        self.registry = registry

    async def decide_next(
        self,
        task: AgentTask,
        context: AgentExecutionContext,
        loop_state: AgentLoopState,
        *,
        available_agent_names: list[str],
        state_context: dict[str, Any],
    ) -> AgentExecution:
        """Ask the model for one schema-checked decision without executing it."""
        allowed_names = set(task.allowed_tool_names)
        available = self.registry.describe_available(
            permissions=set(context.permissions),
            allowed_names=allowed_names,
        )
        return await self.run(
            {
                "instruction": task.instruction,
                "context": _bounded_context(task.context),
                "loop_state": state_context,
                "available_tools": available,
                "available_agents": available_agent_names,
            },
            context,
            skill_names=tuple(task.skill_names),
        )


def _bounded_context(value: dict[str, Any]) -> dict[str, Any]:
    """Keep the original request context within the same prompt budget as loop state."""
    import json

    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(encoded) <= 8_000:
        return value
    return {"bounded_context_summary": encoded[:8_000], "context_truncated": True}


class WorkflowCriticAgent(BaseAgent[CriticInput, WorkflowReview]):
    """Review tool execution and failure evidence using the source integrity Skill."""

    def __init__(self, provider: LLMProvider, skill_loader: SkillsLoader) -> None:
        super().__init__(
            name="workflow_critic_agent",
            role=(
                "Review workflow evidence and return a WorkflowReview object. Always include the required "
                "boolean accepted field, a findings array, and a checked_tool_invocations array. "
                "Never omit accepted and never infer acceptance from missing evidence."
            ),
            input_schema=CriticInput,
            output_schema=WorkflowReview,
            provider=provider,
            skill_loader=skill_loader,
            skill_names=("city_quest_general", "source_integrity"),
        )


class ReadOnlyAnalysisAgent(BaseAgent[CriticInput, WorkflowReview]):
    """A reusable no-tool child for explicitly routed analysis workflows."""

    def __init__(self, provider: LLMProvider, skill_loader: SkillsLoader) -> None:
        super().__init__(
            name="read_only_analysis_agent",
            role="Analyze the supplied structured evidence without invoking tools.",
            input_schema=CriticInput,
            output_schema=WorkflowReview,
            provider=provider,
            skill_loader=skill_loader,
            skill_names=("city_quest_general",),
        )
