"""Small real Python tools used by the generic Phase C workflow example."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

from city_quest.tools.registry import ToolDefinition, ToolExecutionContext, ToolRegistry


class NormalizeUserTextInput(BaseModel):
    """Bounded text input for whitespace normalization."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2_000)


class NormalizeUserTextOutput(BaseModel):
    """Normalized text and deterministic length metadata."""

    normalized_text: str = Field(min_length=1, max_length=2_000)
    original_characters: int = Field(ge=1, le=2_000)
    normalized_characters: int = Field(ge=1, le=2_000)


def normalize_user_text(
    arguments: NormalizeUserTextInput,
    _context: ToolExecutionContext,
) -> NormalizeUserTextOutput:
    """Collapse whitespace without changing words or inventing information."""
    normalized = re.sub(r"\s+", " ", arguments.text).strip()
    if not normalized:
        raise ValueError("Text contains no non-whitespace characters")
    return NormalizeUserTextOutput(
        normalized_text=normalized,
        original_characters=len(arguments.text),
        normalized_characters=len(normalized),
    )


def build_default_tool_registry() -> ToolRegistry:
    """Register the generic local text tool and its explicit permission."""
    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="normalize_user_text",
        description="Collapse whitespace in user text without changing its meaning.",
        input_schema=NormalizeUserTextInput,
        output_schema=NormalizeUserTextOutput,
        required_permissions=frozenset({"text:normalize"}),
        execute=normalize_user_text,
        timeout_seconds=1.0,
        origin="local",
    ))
    return registry
