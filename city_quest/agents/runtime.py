"""Common Agent execution context, Skill injection, schema validation, and trace."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

from city_quest.providers.llm.base import LLMProvider
from city_quest.providers.contracts import StructuredGenerationRequest
from city_quest.skills.loader import SkillDocument, SkillsLoader

logger = logging.getLogger(__name__)

InputT = TypeVar("InputT", bound=BaseModel)
OutputT = TypeVar("OutputT", bound=BaseModel)


@dataclass(frozen=True)
class AgentExecutionContext:
    """Immutable trace and permission state shared through one workflow task."""

    task_id: str
    request_id: str
    correlation_id: str
    permissions: frozenset[str]
    allowed_tool_names: frozenset[str]
    loop_iteration: int | None = None
    loop_remaining_seconds: float | None = None


class AgentActionInputError(ValueError):
    """A Super Agent child call did not match the selected Agent's input contract."""


@dataclass(frozen=True)
class AgentExecution:
    """Validated Agent result and safe call details used by the orchestrator."""

    output: BaseModel
    provider_name: str
    model_name: str
    duration_ms: float
    attempts: int
    is_mock: bool
    skills: tuple[SkillDocument, ...]


class BaseAgent(Generic[InputT, OutputT]):
    """Load declared Skills and request schema-bound structured output."""

    name: str
    role: str
    input_schema: type[InputT]
    output_schema: type[OutputT]

    def __init__(
        self,
        *,
        name: str,
        role: str,
        input_schema: type[InputT],
        output_schema: type[OutputT],
        provider: LLMProvider,
        skill_loader: SkillsLoader,
        skill_names: tuple[str, ...],
    ) -> None:
        self.name = name
        self.role = role
        self.input_schema = input_schema
        self.output_schema = output_schema
        self.provider = provider
        self.skill_loader = skill_loader
        self.skill_names = skill_names

    async def run(
        self,
        raw_input: dict[str, Any],
        context: AgentExecutionContext,
        *,
        skill_names: tuple[str, ...] | None = None,
    ) -> AgentExecution:
        """Validate input, load policy, invoke provider, and validate model output."""
        started = time.perf_counter()
        request_started_at = datetime.now(timezone.utc).isoformat()
        agent_input = self.input_schema.model_validate(raw_input)
        selected_skills = skill_names if skill_names is not None else self.skill_names
        skills = tuple(self.skill_loader.load_many(list(selected_skills), agent_name=self.name))
        instructions = "\n\n".join(
            f"Skill {skill.metadata.name} v{skill.metadata.version}\n{skill.content}"
            for skill in skills
        )
        prompt_context = {
            "task_id": context.task_id,
            "loop_iteration": context.loop_iteration,
            **agent_input.model_dump(mode="json"),
        }
        request = StructuredGenerationRequest(
            agent_name=self.name,
            role=self.role,
            task=str(agent_input.model_dump(mode="json").get("instruction", self.role)),
            context=prompt_context,
            system_instructions=instructions,
            loop_remaining_seconds=context.loop_remaining_seconds,
        )
        preparation_ms = (time.perf_counter() - started) * 1000
        provider_started = time.perf_counter()
        try:
            generation = await self.provider.generate_structured(request, self.output_schema)
        except Exception as error:
            provider_error = getattr(error, "message", None)
            safe_message = (
                provider_error
                if isinstance(provider_error, str)
                else "The Agent provider request failed before a structured result was available."
            )
            logger.error(
                "agent_provider_request_failed",
                extra={
                    "agent_name": self.name,
                    "request_stage": "structured_generation",
                    "provider_name": getattr(self.provider, "name", "unknown"),
                    "model_name": getattr(self.provider, "model", None),
                    "exception_type": type(error).__name__,
                    "safe_error_message": safe_message[:300],
                    "duration_ms": (time.perf_counter() - started) * 1000,
                    "local_preparation_ms": preparation_ms,
                    "provider_elapsed_ms": getattr(error, "elapsed_ms", None)
                    or (time.perf_counter() - provider_started) * 1000,
                    "request_started_at": request_started_at,
                    "request_completed_at": datetime.now(timezone.utc).isoformat(),
                    "input_context_chars": len(json.dumps(prompt_context, ensure_ascii=False, default=str)),
                    "input_instruction_chars": len(request.task) + len(request.system_instructions),
                    "response_schema_chars": len(json.dumps(self.output_schema.model_json_schema(), default=str)),
                    "loop_iteration": context.loop_iteration,
                    "loop_remaining_seconds": context.loop_remaining_seconds,
                    "timeout_occurred": getattr(getattr(error, "code", None), "value", None) == "provider_timeout"
                    or "Timeout" in type(error).__name__,
                    "http_status": getattr(error, "status_code", None),
                    "retry_attempts": getattr(error, "attempt_count", 0),
                    "retryable": getattr(error, "retryable", False),
                    "request_id": context.request_id,
                    "correlation_id": context.correlation_id,
                },
            )
            raise
        output = self.output_schema.model_validate(generation.output)
        logger.info(
            "agent_provider_request_completed",
            extra={
                "agent_name": self.name,
                "request_stage": "structured_generation",
                "provider_name": generation.call.provider_name,
                "model_name": generation.call.model_name,
                "duration_ms": generation.call.duration_ms,
                "local_preparation_ms": preparation_ms,
                "provider_elapsed_ms": generation.call.duration_ms,
                "request_started_at": request_started_at,
                "request_completed_at": datetime.now(timezone.utc).isoformat(),
                "input_context_chars": len(json.dumps(prompt_context, ensure_ascii=False, default=str)),
                "input_instruction_chars": len(request.task) + len(request.system_instructions),
                "response_schema_chars": len(json.dumps(self.output_schema.model_json_schema(), default=str)),
                "input_tokens": generation.call.input_tokens,
                "output_tokens": generation.call.output_tokens,
                "loop_iteration": context.loop_iteration,
                "loop_remaining_seconds": context.loop_remaining_seconds,
                "retry_attempts": generation.call.attempts,
                "is_mock": generation.call.is_mock,
                "request_id": context.request_id,
                "correlation_id": context.correlation_id,
            },
        )
        return AgentExecution(
            output=output,
            provider_name=generation.call.provider_name,
            model_name=generation.call.model_name,
            duration_ms=(time.perf_counter() - started) * 1000,
            attempts=generation.call.attempts,
            is_mock=generation.call.is_mock,
            skills=skills,
        )
