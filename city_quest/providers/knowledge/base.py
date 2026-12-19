"""Knowledge search provider protocol and explicit no-credential implementation."""

from __future__ import annotations

from typing import Protocol

from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import KnowledgeSearchRequest, KnowledgeSearchResponse


class KnowledgeProvider(Protocol):
    """Search place-scoped knowledge and return source metadata and excerpts."""

    async def search(self, request: KnowledgeSearchRequest) -> KnowledgeSearchResponse: ...


class UnconfiguredKnowledgeProvider:
    """Report missing knowledge search configuration without fabricating sources."""

    name = "none"

    async def search(self, request: KnowledgeSearchRequest) -> KnowledgeSearchResponse:
        raise ProviderError(
            self.name,
            ErrorCode.PROVIDER_NOT_CONFIGURED,
            "No knowledge provider is configured.",
        )
