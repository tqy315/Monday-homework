"""Composition root for the reusable Agent, local Tool, and MCP runtimes."""

from __future__ import annotations

from typing import Any

from city_quest.agents.orchestrator import SuperAgentOrchestrator
from city_quest.agents.discovery import DiscoveryWorkflow
from city_quest.core.config import Settings
from city_quest.mcp.client import MCPToolBridge
from city_quest.providers.llm.factory import build_llm_provider
from city_quest.providers.places.factory import build_places_provider
from city_quest.providers.routing.base import build_routing_provider
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.defaults import build_default_tool_registry
from sqlalchemy.orm import Session


class AgentRuntime:
    """Own provider, local registry, Skills, workflow, and optional MCP lifecycle."""

    def __init__(
        self,
        settings: Settings,
        *,
        enable_mcp: bool = False,
        skill_root=None,
    ) -> None:
        self.settings = settings
        self.provider = build_llm_provider(settings)
        self.places_provider = build_places_provider(settings)
        self.routing_provider = build_routing_provider(settings)
        self.registry = build_default_tool_registry()
        self.skills = SkillsLoader(skill_root)
        self.orchestrator = SuperAgentOrchestrator(
            provider=self.provider,
            registry=self.registry,
            skill_loader=self.skills,
            max_iterations=settings.super_agent_max_iterations,
            max_execution_seconds=settings.super_agent_max_seconds,
        )
        self.mcp_bridge = MCPToolBridge(registry=self.registry) if enable_mcp else None

    async def open(self) -> list[str]:
        """Open MCP only when the application composition explicitly enables it."""
        if self.mcp_bridge is None:
            return []
        return await self.mcp_bridge.open()

    async def close(self) -> None:
        """Close MCP processes/sessions and any provider-owned connections."""
        if self.mcp_bridge is not None:
            await self.mcp_bridge.close()
        close = getattr(self.provider, "aclose", None)
        if close is not None:
            await close()
        places_close = getattr(self.places_provider, "aclose", None)
        if places_close is not None:
            await places_close()
        routing_close = getattr(self.routing_provider, "aclose", None)
        if routing_close is not None:
            await routing_close()

    def build_discovery_workflow(self, session: Session) -> DiscoveryWorkflow:
        """Bind the configured Places Provider and shared registry to D3 services."""
        from city_quest.services.discovery import DiscoveryService

        return DiscoveryWorkflow(
            service=DiscoveryService(session, self.places_provider),
            provider=self.provider,
            skill_loader=self.skills,
            registry=self.registry,
        )

    def build_itinerary_workflow(self, session: Session):
        """Bind the shared routing Provider, Tool Registry, and Skills to E3."""
        from city_quest.agents.routes import build_itinerary_workflow

        return build_itinerary_workflow(session, self)

    def build_trip_planning_workflow(self, session: Session):
        """Bind initial AI trip planning to the shared Loop and existing services."""
        from city_quest.agents.trip_planning import AITripPlanningWorkflow

        return AITripPlanningWorkflow(session, self)

    def build_itinerary_revision_workflow(self, session: Session):
        """Bind AI and deterministic edits to the shared itinerary services and Loop."""
        from city_quest.agents.itinerary_modifications import ItineraryRevisionWorkflow

        return ItineraryRevisionWorkflow(session, self)
