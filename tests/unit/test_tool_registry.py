"""Tool Registry authorization, schemas, timeout, and output failure behavior."""

from __future__ import annotations

import asyncio

from pydantic import BaseModel, ConfigDict, Field

from city_quest.tools.defaults import build_default_tool_registry
from city_quest.tools.registry import (
    ToolDefinition,
    ToolErrorCode,
    ToolExecutionContext,
    ToolExecutionError,
    ToolRegistry,
)


def _context(permissions: set[str] | None = None) -> ToolExecutionContext:
    return ToolExecutionContext(
        task_id="tool-task",
        request_id="tool-request",
        correlation_id="tool-correlation",
        actor="test-agent",
        permissions=permissions or set(),
    )


def test_registry_executes_local_function_after_validating_input_and_output() -> None:
    registry = build_default_tool_registry()
    result = asyncio.run(registry.execute(
        "normalize_user_text",
        {"text": "A  B\nC"},
        _context({"text:normalize"}),
    ))
    assert result.output.normalized_text == "A B C"
    assert result.record.origin == "local"
    assert result.record.status == "succeeded"
    assert result.record.input_fields == ["text"]
    assert registry.execution_records == [result.record]


def test_registry_rejects_unknown_tool_missing_permission_and_invalid_arguments() -> None:
    registry = build_default_tool_registry()
    for name, arguments, context, expected in [
        ("missing_tool", {}, _context(), ToolErrorCode.TOOL_NOT_FOUND),
        ("normalize_user_text", {"text": "x"}, _context(), ToolErrorCode.PERMISSION_DENIED),
        ("normalize_user_text", {"text": "x", "unsafe": True}, _context({"text:normalize"}), ToolErrorCode.INVALID_ARGUMENTS),
    ]:
        try:
            asyncio.run(registry.execute(name, arguments, context))
        except ToolExecutionError as error:
            assert error.code == expected
            assert error.record.status in {"failed", "rejected"}
        else:
            raise AssertionError(f"Tool call {name} should have been rejected")


def test_registry_enforces_handler_timeout_and_output_schema() -> None:
    class Input(BaseModel):
        model_config = ConfigDict(extra="forbid")
        value: str

    class Output(BaseModel):
        expected: int

    async def slow_handler(_input: Input, _context: ToolExecutionContext) -> dict:
        await asyncio.sleep(0.1)
        return {"expected": 1}

    registry = ToolRegistry()
    registry.register(ToolDefinition(
        name="slow_tool",
        description="Wait longer than the configured tool timeout.",
        input_schema=Input,
        output_schema=Output,
        required_permissions=frozenset(),
        execute=slow_handler,
        timeout_seconds=0.01,
    ))
    try:
        asyncio.run(registry.execute("slow_tool", {"value": "x"}, _context()))
    except ToolExecutionError as error:
        assert error.code == ToolErrorCode.TOOL_TIMEOUT
        assert error.record.status == "failed"
    else:
        raise AssertionError("Slow Tool should time out")

    invalid = ToolRegistry()
    invalid.register(ToolDefinition(
        name="invalid_output_tool",
        description="Return an invalid typed output.",
        input_schema=Input,
        output_schema=Output,
        required_permissions=frozenset(),
        execute=lambda _input, _context: {"wrong": "shape"},
    ))
    try:
        asyncio.run(invalid.execute("invalid_output_tool", {"value": "x"}, _context()))
    except ToolExecutionError as error:
        assert error.code == ToolErrorCode.INVALID_OUTPUT
    else:
        raise AssertionError("Invalid Tool output should fail schema validation")
