"""Request-scoped identifiers shared by middleware and structured logs."""

from __future__ import annotations

from contextvars import ContextVar, Token
from uuid import uuid4

from fastapi import Request

request_id_context: ContextVar[str] = ContextVar("city_quest_request_id", default="-")


def new_request_id() -> str:
    """Generate a globally unique request identifier."""
    return str(uuid4())


def set_request_id(request_id: str) -> Token[str]:
    """Set the request ID for this async context and return its reset token."""
    return request_id_context.set(request_id)


def reset_request_id(token: Token[str]) -> None:
    """Restore the prior context value after a request finishes."""
    request_id_context.reset(token)


def get_request_id(request: Request) -> str:
    """Return the ID assigned by the request middleware."""
    return getattr(request.state, "request_id", "-")
