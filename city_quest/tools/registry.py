"""Typed Tool Registry for local Python functions and MCP-backed adapters."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)


class ToolErrorCode(StrEnum):
    """Stable Tool Registry execution failure codes."""

    TOOL_NOT_FOUND = "tool_not_found"
    PERMISSION_DENIED = "permission_denied"
    INVALID_ARGUMENTS = "invalid_arguments"
    TOOL_TIMEOUT = "tool_timeout"
    INVALID_OUTPUT = "invalid_tool_output"
    EXECUTION_FAILED = "tool_execution_failed"


class ToolExecutionContext(BaseModel):
    """Identity, trace IDs, and granted capabilities for one Tool call."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    request_id: str
    correlation_id: str
    actor: str
    permissions: set[str] = Field(default_factory=set)


class ToolExecutionRecord(BaseModel):
    """Non-sensitive audit record for success, rejection, or failure."""

    invocation_id: str
    name: str
    origin: Literal["local", "mcp"] | None
    task_id: str
    request_id: str
    correlation_id: str
    status: Literal["succeeded", "rejected", "failed"]
    duration_ms: float = Field(ge=0)
    input_fields: list[str] = Field(default_factory=list)
    output_fields: list[str] = Field(default_factory=list)
    error_code: ToolErrorCode | None = None
    is_mock: bool = False


class ToolExecutionError(Exception):
    """Safe Tool error with its execution record available to workflow traces."""

    def __init__(self, code: ToolErrorCode, message: str, record: ToolExecutionRecord) -> None:
        super().__init__(message)
        self.code = code
        self.record = record


@dataclass(frozen=True)
class ToolDefinition:
    """One explicit tool contract and its execution function."""

    name: str
    description: str
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    required_permissions: frozenset[str]
    execute: Callable[[BaseModel, ToolExecutionContext], Any]
    timeout_seconds: float = 5.0
    origin: Literal["local", "mcp"] = "local"
    is_mock: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_.-]{1,99}", self.name):
            raise ValueError("Tool name must be a lowercase identifier")
        if not self.description.strip():
            raise ValueError("Tool description cannot be blank")
        if not isinstance(self.input_schema, type) or not issubclass(self.input_schema, BaseModel):
            raise TypeError("Tool input_schema must be a Pydantic model class")
        if not isinstance(self.output_schema, type) or not issubclass(self.output_schema, BaseModel):
            raise TypeError("Tool output_schema must be a Pydantic model class")
        if not callable(self.execute):
            raise TypeError("Tool execute must be callable")
        if self.timeout_seconds <= 0:
            raise ValueError("Tool timeout_seconds must be positive")


class ToolExecutionResult(BaseModel):
    """Output schema and audit metadata from an executed tool."""

    output: BaseModel
    record: ToolExecutionRecord


class ToolRegistry:
    """Register tools once and enforce their schemas, permissions, and timeouts."""

    def __init__(self) -> None:
        self._definitions: dict[str, ToolDefinition] = {}
        self._records: list[ToolExecutionRecord] = []
        self._records_lock = threading.Lock()

    def register(self, definition: ToolDefinition) -> None:
        """Add a tool to the allowlist and reject duplicate names."""
        if definition.name in self._definitions:
            raise ValueError(f"Tool '{definition.name}' is already registered")
        self._definitions[definition.name] = definition

    def get(self, name: str) -> ToolDefinition | None:
        """Return a registered definition without executing it."""
        return self._definitions.get(name)

    def unregister(self, name: str) -> None:
        """Remove a lifecycle-scoped tool, such as a disconnected MCP tool."""
        self._definitions.pop(name, None)

    def describe_available(
        self,
        *,
        permissions: set[str],
        allowed_names: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Describe only the tools visible to this Agent and permission context."""
        descriptions = []
        for name in sorted(self._definitions):
            definition = self._definitions[name]
            if allowed_names is not None and name not in allowed_names:
                continue
            if not definition.required_permissions.issubset(permissions):
                continue
            descriptions.append({
                "name": definition.name,
                "description": definition.description,
                "input_schema": definition.input_schema.model_json_schema(),
                "output_schema": definition.output_schema.model_json_schema(),
                "origin": definition.origin,
            })
        return descriptions

    async def execute(
        self,
        name: str,
        raw_arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolExecutionResult:
        """Validate, authorize, execute with a timeout, validate output, and record."""
        started = time.perf_counter()
        invocation_id = str(uuid4())
        definition = self._definitions.get(name)
        input_fields = sorted(raw_arguments) if isinstance(raw_arguments, dict) else []
        base_record = {
            "invocation_id": invocation_id,
            "name": name,
            "origin": definition.origin if definition else None,
            "task_id": context.task_id,
            "request_id": context.request_id,
            "correlation_id": context.correlation_id,
            "input_fields": input_fields,
            "is_mock": definition.is_mock if definition else False,
        }
        if definition is None:
            record = self._record(base_record, "rejected", started, ToolErrorCode.TOOL_NOT_FOUND)
            raise ToolExecutionError(ToolErrorCode.TOOL_NOT_FOUND, "The requested tool is not registered.", record)
        if not definition.required_permissions.issubset(context.permissions):
            record = self._record(base_record, "rejected", started, ToolErrorCode.PERMISSION_DENIED)
            raise ToolExecutionError(ToolErrorCode.PERMISSION_DENIED, "The Agent is not authorized to call this tool.", record)
        try:
            arguments = definition.input_schema.model_validate(raw_arguments)
        except ValidationError as error:
            record = self._record(base_record, "failed", started, ToolErrorCode.INVALID_ARGUMENTS)
            raise ToolExecutionError(ToolErrorCode.INVALID_ARGUMENTS, "Tool arguments failed schema validation.", record) from error

        try:
            output_value = await self._run_handler(definition, arguments, context)
        except asyncio.TimeoutError as error:
            record = self._record(base_record, "failed", started, ToolErrorCode.TOOL_TIMEOUT)
            raise ToolExecutionError(ToolErrorCode.TOOL_TIMEOUT, "Tool execution exceeded its timeout.", record) from error
        except ToolExecutionError:
            raise
        except Exception as error:
            logger.exception(
                "Tool execution failed",
                extra={
                    "correlation_id": context.correlation_id,
                    "error_code": ToolErrorCode.EXECUTION_FAILED.value,
                },
            )
            record = self._record(base_record, "failed", started, ToolErrorCode.EXECUTION_FAILED)
            raise ToolExecutionError(ToolErrorCode.EXECUTION_FAILED, "Tool execution failed.", record) from error

        try:
            output = definition.output_schema.model_validate(output_value)
        except ValidationError as error:
            record = self._record(base_record, "failed", started, ToolErrorCode.INVALID_OUTPUT)
            raise ToolExecutionError(ToolErrorCode.INVALID_OUTPUT, "Tool output failed schema validation.", record) from error
        record = self._record(
            {**base_record, "output_fields": sorted(output.model_fields_set)},
            "succeeded",
            started,
            None,
        )
        return ToolExecutionResult(output=output, record=record)

    async def _run_handler(
        self,
        definition: ToolDefinition,
        arguments: BaseModel,
        context: ToolExecutionContext,
    ) -> Any:
        """Enforce timeout for async handlers and isolate sync handlers in a worker."""
        if inspect.iscoroutinefunction(definition.execute):
            return await asyncio.wait_for(
                definition.execute(arguments, context), timeout=definition.timeout_seconds,
            )
        result = await asyncio.wait_for(
            asyncio.to_thread(definition.execute, arguments, context),
            timeout=definition.timeout_seconds,
        )
        if inspect.isawaitable(result):
            return await asyncio.wait_for(result, timeout=definition.timeout_seconds)
        return result

    def _record(
        self,
        base: dict[str, Any],
        status: Literal["succeeded", "rejected", "failed"],
        started: float,
        error_code: ToolErrorCode | None,
    ) -> ToolExecutionRecord:
        record = ToolExecutionRecord(
            **base,
            status=status,
            duration_ms=(time.perf_counter() - started) * 1000,
            error_code=error_code,
        )
        with self._records_lock:
            self._records.append(record)
        logger.info(
            "tool_execution_%s" % status,
            extra={
                "correlation_id": record.correlation_id,
                "error_code": error_code.value if error_code else None,
            },
        )
        return record

    @property
    def execution_records(self) -> list[ToolExecutionRecord]:
        """Return a thread-safe snapshot of invocation audit records."""
        with self._records_lock:
            return list(self._records)
