"""REST contracts added to connect the web client to existing services."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.engine import URL

from city_quest.core.config import Settings
from city_quest.main import create_app
from city_quest.db.models.place import PlaceDiscovery, PlaceDiscoveryBatch
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType
from city_quest.services.places import PlaceService
from city_quest.providers.contracts import Coordinates, NearbyPlacesResponse, PlaceResult, RouteResponse, RouteStep
from city_quest.agents.schemas import SuperAgentDecision, WorkflowReview
from city_quest.providers.contracts import LLMCallRecord, LLMGenerationResult

ResponseT = TypeVar("ResponseT", bound=BaseModel)


class ExplicitMockLoopLLM:
    """Marked test-only model that calls Route Agent, then finishes after review."""

    name = "phase_2_explicit_mock_loop_llm"
    is_mock = True

    def __init__(self) -> None:
        self.route_agent_called = False

    async def generate_structured(self, request, response_model: type[ResponseT]):
        if response_model is SuperAgentDecision:
            if not self.route_agent_called:
                self.route_agent_called = True
                output = response_model.model_validate({
                    "action": "call_agent",
                    "agent_name": "route_agent",
                    "arguments": {"place_id": request.context["context"]["explicitly_selected_place_id"]},
                    "rationale": "Use Route Agent for the user's selected place.",
                })
            else:
                output = response_model.model_validate({
                    "action": "finish",
                    "final_result": {"summary": "Candidate route evidence was reviewed."},
                    "rationale": "The Critic accepted the route evidence.",
                })
        elif response_model is WorkflowReview:
            output = response_model.model_validate({
                "accepted": True,
                "findings": [],
                "checked_tool_invocations": [],
            })
        else:
            raise AssertionError(f"Unexpected Mock LLM schema {response_model.__name__}")
        return LLMGenerationResult(
            output=output,
            call=LLMCallRecord(
                provider_name=self.name,
                model_name="explicit-test-double",
                duration_ms=0.1,
                attempts=1,
                status="mock",
                is_mock=True,
            ),
        )


class ExplicitMockPlacesProvider:
    name = "phase_g_explicit_mock_places"
    is_mock = True

    async def search_places(self, request, **_trace):
        places = []
        for index, name in enumerate(("联调地点甲", "联调地点乙", "联调地点丙")):
            point = Coordinates(
                longitude=112.90 + index * 0.002,
                latitude=28.20 + index * 0.001,
                coordinate_system="WGS84",
            )
            places.append(PlaceResult(
                provider_place_id=f"phase-g-{index}",
                name=name,
                address="明确标记的 API 测试数据",
                category="景点",
                city_name=request.city,
                coordinates=point,
                source_name=self.name,
                source_type="demo",
                is_mock=True,
            ))
        return NearbyPlacesResponse(places=places, provider_name=self.name, source_type="demo", is_mock=True)

    async def search_nearby(self, request, **trace):
        return await self.search_places(type("Request", (), {"city": "长沙"})(), **trace)

    async def get_place_details(self, request, **_trace):
        raise AssertionError("Place Details is not used by this API flow")


class ExplicitMockRoutingProvider:
    name = "phase_g_explicit_mock_routes"
    is_mock = True

    async def calculate_route(self, request, **_trace):
        distance = 420.0
        return RouteResponse(
            origin=request.origin,
            destination=request.destination,
            travel_mode="walking",
            distance_m=distance,
            duration_s=350,
            geometry=[request.origin, request.destination],
            geometry_status="available",
            segments=[RouteStep(
                sequence_number=1,
                instruction="明确标记的路线测试数据",
                distance_m=distance,
                duration_s=350,
                geometry=[request.origin, request.destination],
            )],
            provider_name=self.name,
            route_status="available",
            is_mock=True,
        )


def _settings(database_path: Path) -> Settings:
    database_url = URL.create("sqlite", database=str(database_path.resolve())).render_as_string(hide_password=False)
    return Settings(_env_file=None, app_env="test", database_url=database_url)


def test_coordinate_conversion_endpoint_uses_shared_backend_transformer(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        response = client.post("/api/v1/coordinates/convert", json={
            "points": [{"longitude": 116.397, "latitude": 39.908, "coordinate_system": "WGS84"}],
            "target": "GCJ02",
        })
    assert response.status_code == 200
    point = response.json()["points"][0]
    assert point["coordinate_system"] == "GCJ02"
    assert point["longitude"] != 116.397
    assert point["latitude"] != 39.908


def test_exploration_catalog_is_empty_until_real_discovery_and_search_reports_missing_provider(
    migrated_database: Path,
) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        created = client.post("/api/v1/explorations", json={
            "owner_id": "web-test",
            "city_id": "changsha",
            "mode": "normal",
        })
        session_id = created.json()["session_id"]
        empty = client.get(f"/api/v1/explorations/{session_id}/discoveries")
        missing_provider = client.post("/api/v1/places/search", json={
            "keywords": "岳麓山",
            "city_id": "changsha",
            "city_name": "长沙",
        })
        unknown_save = client.patch(
            f"/api/v1/explorations/{session_id}/discoveries/unknown/saved",
            json={"saved": True},
        )
    assert created.status_code == 201
    assert empty.status_code == 200 and empty.json() == []
    assert missing_provider.status_code == 503
    assert missing_provider.json()["error"]["code"] == "provider_not_configured"
    assert unknown_save.status_code == 404


def test_favorite_flag_is_independent_from_discovery_status(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        created = client.post("/api/v1/explorations", json={
            "owner_id": "favorite-test",
            "city_id": "changsha",
            "mode": "teacher_demo",
            "demo_start_location": {
                "longitude": 112.9388,
                "latitude": 28.2282,
                "coordinate_system": "WGS84",
            },
        })
        session_id = created.json()["session_id"]
        with app.state.session_factory() as session:
            place = PlaceService(session).upsert(PlaceData(
                name="收藏状态测试地点",
                city_id="changsha",
                category=PlaceCategory.CULTURAL_SITE,
                provider_name="favorite_test",
                provider_place_id="favorite-test-place",
                source_name="explicit test data",
                source_type=PlaceSourceType.DEMO,
            )).place
            batch = PlaceDiscoveryBatch(
                id="favorite-test-batch",
                exploration_id=session_id,
                center_longitude=112.9388,
                center_latitude=28.2282,
                coordinate_system="WGS84",
                search_radius_m=800,
                provider_name="favorite_test",
                position_source="demo_start",
                is_mock=True,
                searched_at=datetime.now(timezone.utc),
            )
            session.add(batch)
            session.flush()
            session.add(PlaceDiscovery(
                id="favorite-test-discovery",
                exploration_id=session_id,
                discovery_batch_id=batch.id,
                place_id=place.id,
                discovered_at=batch.searched_at,
                discovery_longitude=112.9388,
                discovery_latitude=28.2282,
                coordinate_system="WGS84",
                search_radius_m=800,
                discovery_source="favorite_test",
                status="selected",
            ))
            session.commit()

        url = f"/api/v1/explorations/{session_id}/discoveries"
        ordinary = client.get(url).json()[0]
        assert ordinary["status"] == "selected"
        assert ordinary["is_saved"] is False
        assert client.get(f"{url}?status=saved").json() == []

        favorite = client.patch(f"{url}/{place.id}/saved", json={"saved": True}).json()
        assert favorite["status"] == "selected"
        assert favorite["is_saved"] is True
        assert len(client.get(f"{url}?status=saved").json()) == 1

        unfavorited = client.patch(f"{url}/{place.id}/saved", json={"saved": False}).json()
        assert unfavorited["status"] == "selected"
        assert unfavorited["is_saved"] is False
        assert client.get(f"{url}?status=saved").json() == []


def test_search_place_can_be_favorited_without_nearby_discovery_row(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        created = client.post("/api/v1/explorations", json={
            "owner_id": "search-favorite-test", "city_id": "changsha", "mode": "teacher_demo",
            "demo_start_location": {"longitude": 112.9388, "latitude": 28.2282, "coordinate_system": "WGS84"},
        })
        session_id = created.json()["session_id"]
        with app.state.session_factory() as session:
            place = PlaceService(session).upsert(PlaceData(
                name="搜索收藏测试地点", city_id="changsha",
                category=PlaceCategory.CULTURAL_SITE,
                coordinates={"longitude": 112.95, "latitude": 28.23, "coordinate_system": "WGS84"},
                provider_name="search_test", provider_place_id="search-favorite-place",
                source_name="search_test", source_type=PlaceSourceType.PROVIDER,
            )).place
        response = client.patch(
            f"/api/v1/explorations/{session_id}/discoveries/{place.id}/saved",
            json={"saved": True},
        )
        assert response.status_code == 200, response.text
        assert response.json()["is_saved"] is True
        assert response.json()["status"] == "discovered"
        assert len(client.get(f"/api/v1/explorations/{session_id}/discoveries?status=saved").json()) == 1

def test_trail_delete_endpoint_clears_only_session_trail(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        first_response = client.post("/api/v1/explorations", json={
            "owner_id": "trail-clear-test",
            "city_id": "changsha",
            "mode": "teacher_demo",
            "demo_start_location": {
                "longitude": 112.9388,
                "latitude": 28.2282,
                "coordinate_system": "WGS84",
            },
        })
        second_response = client.post("/api/v1/explorations", json={
            "owner_id": "trail-clear-test",
            "city_id": "changsha",
            "mode": "teacher_demo",
            "demo_start_location": {
                "longitude": 112.95,
                "latitude": 28.2282,
                "coordinate_system": "WGS84",
            },
        })
        first_id = first_response.json()["session_id"]
        second_id = second_response.json()["session_id"]
        cleared = client.delete(f"/api/v1/explorations/{first_id}/trail")
        first_trail = client.get(f"/api/v1/explorations/{first_id}/trail")
        second_trail = client.get(f"/api/v1/explorations/{second_id}/trail")
        retained_session = client.get(f"/api/v1/explorations/{first_id}")
    assert first_response.status_code == 201
    assert second_response.status_code == 201
    assert cleared.status_code == 200
    assert cleared.json() == {"session_id": first_id, "deleted_count": 1}
    assert first_trail.status_code == 200 and first_trail.json() == []
    assert second_trail.status_code == 200 and len(second_trail.json()) == 1
    assert retained_session.status_code == 200


def test_frontend_development_origin_is_allowed(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        for method in ("POST", "DELETE"):
            response = client.options(
                "/api/v1/explorations",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "content-type",
                },
            )
            assert response.status_code == 200
            assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_web_client_flow_search_plan_propose_inspect_and_accept_with_explicit_mocks(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    app.state.agent_runtime.places_provider = ExplicitMockPlacesProvider()
    app.state.agent_runtime.routing_provider = ExplicitMockRoutingProvider()
    loop_llm = ExplicitMockLoopLLM()
    app.state.agent_runtime.orchestrator.tool_agent.provider = loop_llm
    app.state.agent_runtime.orchestrator.critic_agent.provider = loop_llm
    with TestClient(app) as client:
        search = client.post("/api/v1/places/search", json={
            "keywords": "课程联调",
            "city_id": "changsha",
            "city_name": "长沙",
            "limit": 10,
        })
        assert search.status_code == 200, search.text
        places = search.json()["places"]
        assert len(places) == 3
        assert all(item["is_mock"] for item in places)
        ids = [item["place"]["id"] for item in places]

        created = client.post("/api/v1/itineraries", json={
            "owner_id": "web-test",
            "city_id": "changsha",
            "title": "联调行程",
            "selected_place_ids": ids[:2],
            "travel_mode": "walking",
        })
        assert created.status_code == 201, created.text
        itinerary_id = created.json()["itinerary_id"]
        active = client.get(f"/api/v1/itineraries/{itinerary_id}").json()
        assert active["version_number"] == 1
        assert len(active["route_segments"]) == 1
        assert active["route_segments"][0]["is_mock"] is True

        proposal = client.post(
            f"/api/v1/itineraries/{itinerary_id}/places/{ids[2]}/proposal",
            json={"actor_id": "web-test", "expected_revision": active["state_revision"]},
        )
        assert proposal.status_code == 200, proposal.text
        result = proposal.json()
        assert result["candidate"]["status"] == "candidate"
        assert result["workflow"]["status"] == "awaiting_user_confirmation"
        assert result["workflow"]["tool_invocations"]
        assert result["workflow"]["orchestrator"] == "super_agent_loop"
        assert result["workflow"]["loop_status"] == "succeeded"
        assert result["workflow"]["terminal_reason"] == "success"
        event_types = [event["event_type"] for event in result["workflow"]["loop_trace"]["events"]]
        assert event_types[:4] == [
            "loop_started", "decision_started", "decision_completed", "agent_started",
        ]
        agent_completed_index = event_types.index("agent_completed")
        child_tool_events = event_types[4:agent_completed_index]
        assert child_tool_events.count("tool_started") == len(result["workflow"]["tool_invocations"])
        assert child_tool_events.count("tool_completed") == len(result["workflow"]["tool_invocations"])
        assert event_types[agent_completed_index + 1:] == [
            "critic_started", "critic_completed", "loop_completed",
        ]
        assert any(item["agent_name"] == "route_agent" for item in result["workflow"]["agent_invocations"])
        assert all(item["is_mock"] for item in result["workflow"]["agent_invocations"])

        still_active = client.get(f"/api/v1/itineraries/{itinerary_id}").json()
        assert still_active["version_number"] == 1
        accepted = client.post(f"/api/v1/itineraries/{itinerary_id}/accept", json={
            "actor_id": "web-test",
            "expected_revision": still_active["state_revision"],
        })
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["version_number"] == 2
        assert len(accepted.json()["stops"]) == 3


def test_search_place_can_be_proposed_without_prior_discovery_row(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    app.state.agent_runtime.places_provider = ExplicitMockPlacesProvider()
    app.state.agent_runtime.routing_provider = ExplicitMockRoutingProvider()
    loop_llm = ExplicitMockLoopLLM()
    app.state.agent_runtime.orchestrator.tool_agent.provider = loop_llm
    app.state.agent_runtime.orchestrator.critic_agent.provider = loop_llm
    with TestClient(app) as client:
        search = client.post("/api/v1/places/search", json={
            "keywords": "搜索后加入候选",
            "city_id": "changsha",
            "city_name": "长沙",
            "limit": 10,
        })
        ids = [item["place"]["id"] for item in search.json()["places"]]
        exploration = client.post("/api/v1/explorations", json={
            "owner_id": "proposal-search-test",
            "city_id": "changsha",
            "mode": "teacher_demo",
            "demo_start_location": {
                "longitude": 112.9,
                "latitude": 28.2,
                "coordinate_system": "WGS84",
            },
        }).json()
        session_id = exploration["session_id"]
        created = client.post("/api/v1/itineraries", json={
            "owner_id": "proposal-search-test",
            "city_id": "changsha",
            "title": "搜索候选测试",
            "selected_place_ids": ids[:2],
            "travel_mode": "walking",
            "exploration_id": session_id,
        })
        assert created.status_code == 201, created.text
        active = created.json()
        proposal = client.post(
            f"/api/v1/itineraries/{active['itinerary_id']}/places/{ids[2]}/proposal",
            json={
                "actor_id": "proposal-search-test",
                "expected_revision": active["state_revision"],
                "exploration_id": session_id,
            },
        )
        assert proposal.status_code == 200, proposal.text
        assert proposal.json()["candidate"]["status"] == "candidate"
        discoveries = client.get(f"/api/v1/explorations/{session_id}/discoveries").json()
        assert ids[2] in {item["place"]["id"] for item in discoveries}
