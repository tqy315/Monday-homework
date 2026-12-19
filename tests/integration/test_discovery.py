"""D3 discovery trigger, persistence, state separation, and Agent/Tool wiring."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from city_quest.agents.discovery import DiscoveryAgentOutput, DiscoveryWorkflow
from city_quest.agents.runtime import AgentExecutionContext
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.domain.coordinates import GeoPoint
from city_quest.domain.discovery import DiscoverySettings, DiscoveryStatus
from city_quest.db.models.place import PlaceDiscovery
from city_quest.providers.contracts import (
    LLMCallRecord,
    LLMGenerationResult,
    NearbyPlacesRequest,
    NearbyPlacesResponse,
    PlaceResult,
    StructuredGenerationRequest,
)
from city_quest.providers.places.base import UnconfiguredPlacesProvider
from city_quest.services.discovery import DiscoveryService
from city_quest.skills.loader import SkillsLoader


class MockNearbyProvider:
    """Explicit demo provider. Its response is marked is_mock=True."""

    name = "demo_places"

    def __init__(self) -> None:
        self.calls = 0

    async def search_nearby(self, request: NearbyPlacesRequest, **_trace) -> NearbyPlacesResponse:
        self.calls += 1
        return NearbyPlacesResponse(
            provider_name=self.name,
            source_type="demo",
            is_mock=True,
            places=[
                PlaceResult(
                    provider_place_id="demo-poi-1",
                    name="长沙演示公园",
                    address="长沙市演示区示例路 1 号",
                    category="公园",
                    city_name="长沙市",
                    coordinates={
                        "longitude": request.center.longitude,
                        "latitude": request.center.latitude,
                        "coordinate_system": "WGS84",
                    },
                    source_name=self.name,
                    source_type="demo",
                    is_mock=True,
                ),
                # The same provider ID must not create a second discovery row.
                PlaceResult(
                    provider_place_id="demo-poi-1",
                    name="长沙演示公园（重复响应）",
                    address="长沙市演示区示例路 1 号",
                    category="公园",
                    city_name="长沙市",
                    coordinates={
                        "longitude": request.center.longitude,
                        "latitude": request.center.latitude,
                        "coordinate_system": "WGS84",
                    },
                    source_name=self.name,
                    source_type="demo",
                    is_mock=True,
                ),
            ],
        )

    async def search_places(self, *args, **kwargs):  # pragma: no cover - protocol completeness
        raise NotImplementedError

    async def get_place_details(self, *args, **kwargs):  # pragma: no cover - protocol completeness
        raise NotImplementedError


class MockDiscoveryLLM:
    """Structured test double with explicit mock provenance."""

    name = "test_mock_llm"

    async def generate_structured(self, request: StructuredGenerationRequest, response_model):
        candidates = request.context["candidates"]
        first = candidates[0]["place_id"] if candidates else None
        output = DiscoveryAgentOutput(
            selected_place_ids=[first] if first else [],
            explanations={first: "与探索位置相符的演示候选"} if first else {},
            summary="根据工具返回的候选地点完成筛选。",
        )
        return LLMGenerationResult(
            output=response_model.model_validate(output.model_dump()),
            call=LLMCallRecord(
                provider_name=self.name,
                model_name="explicit-test-double",
                duration_ms=0.1,
                attempts=1,
                status="mock",
                is_mock=True,
            ),
        )


def _point(longitude: float) -> GeoPoint:
    return GeoPoint(longitude=longitude, latitude=28.2282, coordinate_system="WGS84")


def _service(database_path, provider, now_fn):
    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    session = Session(engine)
    service = DiscoveryService(
        session,
        provider,
        settings=DiscoverySettings(
            search_radius_m=800,
            movement_trigger_m=150,
            cooldown_seconds=30,
            max_results=20,
        ),
        now_fn=now_fn,
    )
    return engine, session, service


def test_discovery_threshold_cooldown_and_cache_are_real(migrated_database) -> None:
    current_time = [datetime(2026, 12, 16, tzinfo=timezone.utc)]
    provider = MockNearbyProvider()
    engine, session, service = _service(migrated_database, provider, lambda: current_time[0])
    try:
        first_decision, first = asyncio.run(service.discover(
            "exploration-1", _point(112.9388), position_source="gps", city="长沙市",
        ))
        assert first_decision.reason == "search_executed"
        assert len(first) == 1
        assert provider.calls == 1

        _, too_close = asyncio.run(service.discover(
            "exploration-1", _point(112.9397), position_source="gps", city="长沙市",
        ))
        assert too_close == []
        assert provider.calls == 1

        _, cooldown = asyncio.run(service.discover(
            "exploration-1", _point(112.9410), position_source="gps", city="长沙市",
        ))
        assert cooldown == []
        assert provider.calls == 1

        current_time[0] += timedelta(seconds=31)
        _, after_cooldown = asyncio.run(service.discover(
            "exploration-1", _point(112.9410), position_source="gps", city="长沙市",
        ))
        assert after_cooldown == []  # same Place is cached for this exploration
        assert provider.calls == 2
    finally:
        session.close()
        engine.dispose()


def test_discovered_and_selected_are_separate_and_duplicates_are_suppressed(migrated_database) -> None:
    provider = MockNearbyProvider()
    engine, session, service = _service(
        migrated_database,
        provider,
        lambda: datetime(2026, 12, 16, tzinfo=timezone.utc),
    )
    try:
        _, candidates = asyncio.run(service.discover(
            "exploration-2", _point(112.9388), position_source="gps", city="长沙市",
        ))
        assert len(candidates) == 1
        rows = service.list_discoveries("exploration-2")
        assert len(rows) == 1
        assert rows[0].status == DiscoveryStatus.DISCOVERED.value
        assert rows[0].is_new_to_user is True

        selected = service.update_status("exploration-2", candidates[0].place_id, DiscoveryStatus.SELECTED)
        assert selected.status == DiscoveryStatus.SELECTED.value
        assert session.scalar(select(PlaceDiscovery).where(
            PlaceDiscovery.exploration_id == "exploration-2",
        )).status == "selected"
        # D3 deliberately has no itinerary write path. Selection only updates discovery state.
        assert not hasattr(selected, "itinerary_id")
        selected_row = service.repository.get_discovery("exploration-2", candidates[0].place_id)
        assert selected_row is not None
        assert selected_row.is_saved is False
    finally:
        session.close()
        engine.dispose()


def test_provider_without_key_is_explicitly_unavailable(migrated_database) -> None:
    engine, session, service = _service(
        migrated_database,
        UnconfiguredPlacesProvider(),
        lambda: datetime(2026, 12, 16, tzinfo=timezone.utc),
    )
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(service.discover(
                "exploration-3", _point(112.9388), position_source="gps", city="长沙市",
            ))
        assert error.value.code == ErrorCode.PROVIDER_NOT_CONFIGURED
        assert service.list_discoveries("exploration-3") == []
    finally:
        session.close()
        engine.dispose()


def test_discovery_tool_and_agent_use_real_registry_boundary(migrated_database) -> None:
    provider = MockNearbyProvider()
    engine, session, service = _service(
        migrated_database,
        provider,
        lambda: datetime(2026, 12, 16, tzinfo=timezone.utc),
    )
    try:
        workflow = DiscoveryWorkflow(
            service=service,
            provider=MockDiscoveryLLM(),
            skill_loader=SkillsLoader(),
        )
        context = AgentExecutionContext(
            task_id="task-discovery",
            request_id="request-discovery",
            correlation_id="correlation-discovery",
            permissions=frozenset({"places:discover"}),
            allowed_tool_names=frozenset({"discover_nearby_places"}),
        )
        tool_output, agent_execution, tool_result = asyncio.run(workflow.run({
            "exploration_id": "exploration-4",
            "current": _point(112.9388),
            "position_source": "gps",
            "city": "长沙市",
        }, context))
        assert tool_result.record.name == "discover_nearby_places"
        assert tool_result.record.status == "succeeded"
        assert tool_output.is_mock is True
        assert agent_execution.output.selected_place_ids == [tool_output.candidates[0].place_id]
        assert agent_execution.output.selected_place_ids[0] in {
            candidate.place_id for candidate in tool_output.candidates
        }
    finally:
        session.close()
        engine.dispose()
