"""Local CITY QUEST MCP server exposing non-mutating runtime capability status."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from city_quest.core.config import Settings

server = FastMCP(
    "city-quest-runtime",
    instructions="Reports configured provider capability only. It does not search places or calculate routes.",
)


@server.tool()
def get_provider_readiness(capability: str) -> dict[str, str | bool]:
    """Inspect whether a provider capability is configured without exposing secrets."""
    settings = Settings()
    providers = {
        "places": (settings.places_provider, settings.amap_web_service_key),
        "routing": (settings.routing_provider, settings.amap_web_service_key),
        "knowledge": (settings.knowledge_provider, None),
        "llm": (settings.llm_provider, settings.openai_api_key),
    }
    if capability not in providers:
        raise ValueError("Unsupported provider capability")
    provider_name, credential = providers[capability]
    configured = provider_name != "none" and credential is not None
    return {
        "capability": capability,
        "provider": provider_name,
        "configured": configured,
        "status": "configured" if configured else "provider_not_configured",
        "is_mock": False,
    }


if __name__ == "__main__":
    server.run(transport="stdio")
