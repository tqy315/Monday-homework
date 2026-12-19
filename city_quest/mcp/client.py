"""Lifecycle-managed MCP stdio client with discovered tools adapted to Registry."""

from __future__ import annotations

import json
import re
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from jsonschema import ValidationError as JSONSchemaValidationError, validate as validate_json_schema
from pydantic import BaseModel, ConfigDict, create_model

from city_quest.core.config import PROJECT_ROOT
from city_quest.tools.registry import ToolDefinition, ToolExecutionContext, ToolRegistry


class MCPClientError(Exception):
    """Protocol, session, discovery, or remote tool failure without secret details."""


class MCPToolBridge:
    """Discover one MCP server and route its remote calls through local policy."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        server_name: str = "city_quest_local",
        command: str | None = None,
        args: list[str] | None = None,
        server_env: dict[str, str] | None = None,
        cwd: Path = PROJECT_ROOT,
    ) -> None:
        self.registry = registry
        self.server_name = server_name
        self.command = command or sys.executable
        self.args = args or ["-m", "city_quest.mcp.server"]
        self.server_env = server_env
        self.cwd = cwd
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._tool_names: set[str] = set()

    async def open(self) -> list[str]:
        """Start the configured MCP server, initialize protocol, discover and register tools."""
        if self._session is not None:
            raise MCPClientError("MCP bridge is already open")
        stack = AsyncExitStack()
        try:
            await stack.__aenter__()
            read_stream, write_stream = await stack.enter_async_context(stdio_client(
                StdioServerParameters(
                    command=self.command,
                    args=self.args,
                    env=self.server_env,
                    cwd=self.cwd,
                )
            ))
            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            await session.initialize()
            listed = await session.list_tools()
            self._session = session
            self._stack = stack
            for remote_tool in listed.tools:
                self._register_remote_tool(remote_tool)
            return sorted(self._tool_names)
        except Exception as error:
            await stack.aclose()
            for tool_name in self._tool_names:
                self.registry.unregister(tool_name)
            self._tool_names.clear()
            self._session = None
            self._stack = None
            if isinstance(error, MCPClientError):
                raise
            raise MCPClientError("MCP server failed to initialize or list tools") from error

    async def close(self) -> None:
        """Close MCP session and subprocess resources, then unregister remote tools."""
        stack = self._stack
        try:
            if stack is not None:
                await stack.aclose()
        finally:
            for tool_name in self._tool_names:
                self.registry.unregister(tool_name)
            self._tool_names.clear()
            self._session = None
            self._stack = None

    def _register_remote_tool(self, remote_tool: Any) -> None:
        name = f"mcp.{self.server_name}.{remote_tool.name}"
        schema = remote_tool.inputSchema
        output_schema_json = remote_tool.outputSchema
        input_model = _input_model(name, schema)
        output_model = _output_model(name, output_schema_json)

        async def execute(arguments: BaseModel, _context: ToolExecutionContext) -> BaseModel:
            if self._session is None:
                raise MCPClientError("MCP client session is closed")
            input_data = arguments.model_dump(mode="json", exclude_none=True)
            try:
                validate_json_schema(instance=input_data, schema=schema)
            except JSONSchemaValidationError as error:
                raise MCPClientError("Arguments do not match the discovered MCP input schema") from error
            result = await self._session.call_tool(
                remote_tool.name,
                input_data,
            )
            if result.isError:
                raise MCPClientError(f"MCP tool '{remote_tool.name}' returned an error")
            payload = dict(result.structuredContent) if result.structuredContent else {
                "content": [
                    {"type": item.type, "text": getattr(item, "text", None)}
                    for item in result.content
                ]
            }
            if output_schema_json:
                try:
                    validate_json_schema(instance=payload, schema=output_schema_json)
                except JSONSchemaValidationError as error:
                    raise MCPClientError("Result does not match the discovered MCP output schema") from error
            return output_model.model_validate({"payload": payload})

        self.registry.register(ToolDefinition(
            name=name,
            description=remote_tool.description or f"Remote MCP tool {remote_tool.name}",
            input_schema=input_model,
            output_schema=output_model,
            required_permissions=frozenset({f"mcp:{self.server_name}:{remote_tool.name}"}),
            execute=execute,
            timeout_seconds=15,
            origin="mcp",
            is_mock=False,
        ))
        self._tool_names.add(name)


def _input_model(name: str, json_schema: dict[str, Any]) -> type[BaseModel]:
    """Translate discovered JSON Schema fields into a strict Pydantic model."""
    properties = json_schema.get("properties", {})
    required = set(json_schema.get("required", []))
    fields: dict[str, tuple[Any, Any]] = {}
    for field_name, field_schema in properties.items():
        annotation = _annotation_for_schema(field_schema)
        default = ... if field_name in required else field_schema.get("default", None)
        fields[field_name] = (annotation, default)
    model_name = f"MCPInput_{re.sub(r'[^A-Za-z0-9_]', '_', name)}"
    return create_model(
        model_name,
        __config__=ConfigDict(extra="forbid"),
        **fields,
    )


def _annotation_for_schema(schema: dict[str, Any]) -> Any:
    """Map the common MCP JSON Schema scalar/container types to Python typing."""
    from typing import Any as AnyType

    kind = schema.get("type")
    if kind == "string":
        return str
    if kind == "integer":
        return int
    if kind == "number":
        return float
    if kind == "boolean":
        return bool
    if kind == "array":
        item_type = _annotation_for_schema(schema.get("items", {}))
        return list[item_type]
    if kind == "object":
        return dict[str, AnyType]
    if kind is None or isinstance(kind, list):
        return AnyType
    raise MCPClientError(f"Unsupported MCP JSON Schema type '{kind}'")


def _output_model(name: str, json_schema: dict[str, Any] | None) -> type[BaseModel]:
    """Keep MCP output separately schema-checked by local Registry envelope."""
    model_name = f"MCPOutput_{re.sub(r'[^A-Za-z0-9_]', '_', name)}"
    return create_model(
        model_name,
        __config__=ConfigDict(extra="forbid"),
        payload=(dict[str, Any], ...),
    )
