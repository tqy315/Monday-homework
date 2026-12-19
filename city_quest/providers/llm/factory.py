"""Select a configured vendor adapter or explicit no-credential provider."""

from city_quest.core.config import Settings
from city_quest.providers.llm.base import LLMProvider, UnconfiguredLLMProvider
from city_quest.providers.llm.openai_adapter import OpenAIProvider


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Build the requested adapter without making a network call at startup."""
    if settings.llm_provider == "openai" and settings.openai_api_key is not None:
        return OpenAIProvider(settings)
    return UnconfiguredLLMProvider(settings.llm_provider)
