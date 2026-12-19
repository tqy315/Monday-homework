"""Vendor-neutral structured LLM provider contract and missing-provider behavior."""

from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import LLMGenerationResult, StructuredGenerationRequest

ResponseT = TypeVar("ResponseT", bound=BaseModel)


class LLMProvider(Protocol):
    """Generate typed output while returning provider call metadata."""

    name: str

    async def generate_structured(
        self,
        request: StructuredGenerationRequest,
        response_model: type[ResponseT],
    ) -> LLMGenerationResult[ResponseT]: ...


class UnconfiguredLLMProvider:
    """Explicit no-credential provider. It never fabricates model responses."""

    def __init__(self, provider_name: str = "none") -> None:
        self.name = provider_name

    async def generate_structured(
        self,
        request: StructuredGenerationRequest,
        response_model: type[ResponseT],
    ) -> LLMGenerationResult[ResponseT]:
        raise ProviderError(
            self.name,
            ErrorCode.PROVIDER_NOT_CONFIGURED,
            f"The configured LLM provider '{self.name}' has no credentials.",
            status_code=503,
        )
