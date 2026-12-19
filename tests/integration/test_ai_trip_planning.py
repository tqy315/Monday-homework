"""AI-led multi-day trip planning using clearly marked local Mock Providers."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import TypeVar

from fastapi.testclient import TestClient
import pytest
from pydantic import BaseModel

from city_quest.agents.schemas import SuperAgentDecision, WorkflowReview
from city_quest.agents.discovery import DiscoveryAgentOutput
from city_quest.agents.trip_planning import AITripPlanningWorkflow, _validate_route_place_ids
from city_quest.agents.runtime import AgentActionInputError
from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.db.models.itinerary import ItineraryVersion, Trip
from city_quest.domain.trip_planning import TripPlanningRequest
from city_quest.main import create_app
from city_quest.providers.contracts import (
    Coordinates,
    LLMCallRecord,
    LLMGenerationResult,
    NearbyPlacesResponse,
    PlaceResult,
    RouteResponse,
    RouteStep,
)
from city_quest.providers.routing.base import build_routing_provider
from city_quest.services.itineraries import ItineraryService

ResponseT = TypeVar("ResponseT", bound=BaseModel)


class MockTripPlacesProvider:
    name = "phase_3_explicit_mock_places"
    is_mock = True

    async def search_places(self, request, **_trace):
        records = [
            ("must", "岳麓书院", "历史文化", 112.9350, 28.1850),
            ("museum", "Mock 城市博物馆", "博物馆", 112.9360, 28.1860),
            ("park", "Mock 湖畔公园", "自然风光", 112.9370, 28.1870),
        ]
        return NearbyPlacesResponse(
            provider_name=self.name,
            is_mock=True,
            source_type="demo",
            places=[PlaceResult(
                provider_place_id=f"phase3-{key}",
                name=name,
                address="测试 Provider 返回的 Mock 地址",
                category=category,
                city_name=request.city,
                coordinates=Coordinates(
                    longitude=longitude,
                    latitude=latitude,
                    coordinate_system="GCJ02",
                ),
                source_name=self.name,
                source_type="demo",
                is_mock=True,
            ) for key, name, category, longitude, latitude in records],
        )

    async def search_nearby(self, request, **trace):
        raise AssertionError("Trip planning uses keyword search")

    async def get_place_details(self, request, **trace):
        raise AssertionError("Trip planning does not fetch details")


class EmptyTripPlacesProvider(MockTripPlacesProvider):
    async def search_places(self, request, **_trace):
        return NearbyPlacesResponse(
            provider_name=self.name,
            is_mock=True,
            source_type="demo",
            places=[],
        )


class TenTripPlacesProvider(MockTripPlacesProvider):
    name = "phase_3_explicit_mock_ten_places"

    async def search_places(self, request, **_trace):
        return NearbyPlacesResponse(
            provider_name=self.name,
            is_mock=True,
            source_type="demo",
            places=[PlaceResult(
                provider_place_id=f"phase3-ten-{index}",
                name=f"Mock 长沙文化地点 {index + 1}",
                address=f"测试 Provider Mock 地址 {index + 1}",
                category="文化景点",
                city_name=request.city,
                coordinates=Coordinates(
                    longitude=112.93 + index * 0.002,
                    latitude=28.18 + index * 0.002,
                    coordinate_system="GCJ02",
                ),
                source_name=self.name,
                source_type="demo",
                is_mock=True,
            ) for index in range(10)],
        )


class MockTripRoutingProvider:
    name = "phase_3_explicit_mock_routing"
    is_mock = True

    def __init__(self):
        self.calls = []

    async def calculate_route(self, request, **_trace):
        self.calls.append(request)
        geometry = [request.origin, request.destination]
        return RouteResponse(
            origin=request.origin,
            destination=request.destination,
            travel_mode="walking",
            distance_m=900,
            duration_s=720,
            geometry=geometry,
            geometry_status="available",
            segments=[RouteStep(
                sequence_number=1,
                instruction="Explicit Mock walking route",
                distance_m=900,
                duration_s=720,
                geometry=geometry,
            )],
            provider_name=self.name,
            route_status="available",
            is_mock=True,
        )


class MockTripPlanningLLM:
    name = "phase_3_explicit_mock_llm"
    is_mock = True

    def __init__(self):
        self.requests = []
        self.critic_count = 0
        self.discovery_started = False
        self.discovery_retry_issued = False
        self.route_issued = False

    async def generate_structured(self, request, response_model: type[ResponseT]):
        self.requests.append(request)
        if response_model is SuperAgentDecision:
            if request.agent_name == "super_agent":
                state = request.context["loop_state"]
                completed = [
                    result for result in state["recent_execution_results"]
                    if result["action"] == "call_agent" and result["status"] == "succeeded"
                ]
                if (
                    completed
                    and completed[-1]["actor"] == "discovery_agent"
                    and completed[-1]["result"].get(
                        "provider_place_count",
                        len(completed[-1]["result"].get("provider_places", [])),
                    ) == 0
                ):
                    output = response_model.model_validate({
                        "action": "fail",
                        "failure_reason": "The real Provider returned no places, so no factual plan can be formed.",
                        "rationale": "Stop without inventing locations when Provider search has no results.",
                    })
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
                if not self.discovery_started:
                    self.discovery_started = True
                    output = response_model.model_validate({
                        "action": "call_agent",
                        "agent_name": "discovery_agent",
                        "arguments": {"topics": ["interest_0", "must_visit_0"]},
                        "rationale": "Search the requested interest and required place using Provider evidence.",
                    })
                elif (
                    state["critic_findings"]
                    and not self.discovery_retry_issued
                ):
                    self.discovery_retry_issued = True
                    output = response_model.model_validate({
                        "action": "call_agent",
                        "agent_name": "discovery_agent",
                        "arguments": {"topics": ["interest_1"]},
                        "rationale": "Follow the Critic finding by searching another declared user interest.",
                    })
                elif not self.route_issued:
                    self.route_issued = True
                    places = completed[-1]["result"]["selected_places"]
                    output = response_model.model_validate({
                        "action": "call_agent",
                        "agent_name": "route_agent",
                        "arguments": {"days": [
                            {
                                "date": "2027-05-01",
                                "theme": "文化与博物馆",
                                "overview": "安排两处有 Provider 结果的文化地点。",
                                "stops": [
                                    {"place_id": places[0]["place_id"], "arrival_time": "09:00", "visit_duration_min": 90, "notes": "建议参观"},
                                    {"place_id": places[1]["place_id"], "arrival_time": "12:00", "visit_duration_min": 75, "notes": "建议参观"},
                                ],
                                "notes": "午餐时间由用户自行安排。",
                            },
                            {
                                "date": "2027-05-02",
                                "theme": "自然漫步",
                                "overview": "以轻松步行为主。",
                                "stops": [
                                    {"place_id": places[2]["place_id"], "arrival_time": "10:00", "visit_duration_min": 120, "notes": "建议参观"},
                                ],
                                "notes": "未设置住宿起点。",
                            },
                        ]},
                        "rationale": "Arrange the searched Provider places across both requested dates.",
                    })
                else:
                    output = response_model.model_validate({
                        "action": "finish",
                        "final_result": {"summary": "The two-day candidate passed itinerary and route review."},
                        "rationale": "Provider-backed places, required stops, dates, and route evidence are complete.",
                    })
        elif response_model is DiscoveryAgentOutput:
            candidates = request.context["candidates"]
            output = response_model.model_validate({
                "selected_place_ids": [item["place_id"] for item in candidates],
                "explanations": {},
                "summary": "Selected only the supplied Provider places for this Mock test.",
            })
        elif response_model is WorkflowReview:
            self.critic_count += 1
            output = response_model.model_validate({
                "accepted": True,
                "findings": [],
                "checked_tool_invocations": [],
            })
        else:
            raise AssertionError(f"Unexpected schema {response_model.__name__}")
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


class NineOfTenPlanningLLM:
    name = "phase_3_explicit_mock_nine_of_ten_llm"
    is_mock = True

    def __init__(
        self,
        *,
        include_unselected_route_place: bool = False,
        invalid_topic: bool = False,
    ):
        self.requests = []
        self.route_started = False
        self.include_unselected_route_place = include_unselected_route_place
        self.invalid_topic = invalid_topic

    async def generate_structured(self, request, response_model: type[ResponseT]):
        self.requests.append(request)
        if response_model is SuperAgentDecision:
            state = request.context["loop_state"]
            discovery_results = [
                item for item in state["recent_execution_results"]
                if item["actor"] == "discovery_agent" and item["status"] == "succeeded"
            ]
            route_rejection = next((
                item for item in state["recent_execution_results"]
                if item["actor"] == "route_agent" and item["status"] == "rejected"
            ), None)
            discovery_rejection = next((
                item for item in state["recent_execution_results"]
                if item["actor"] == "discovery_agent" and item["status"] == "rejected"
            ), None)
            if route_rejection or discovery_rejection:
                output = response_model.model_validate({
                    "action": "fail",
                    "failure_reason": "An Agent supplied an input outside its validated handoff contract.",
                    "rationale": "Stop after the rejected Agent input has been reviewed.",
                })
            elif not discovery_results:
                output = response_model.model_validate({
                    "action": "call_agent",
                    "agent_name": "discovery_agent",
                    "arguments": {"topics": ["invalid_topic"] if self.invalid_topic else ["interest_0"]},
                    "rationale": "Search the exact declared culture topic.",
                })
            elif not self.route_started:
                self.route_started = True
                discovery_result = discovery_results[-1]["result"]
                selected = list(discovery_result["selected_places"])
                if self.include_unselected_route_place:
                    selected.append({"place_id": "phase3-ten-9", "name": "Unselected provider result"})
                days = []
                day_ranges = [(0, 3), (3, 6), (6, len(selected))]
                for day_index, (first_place, end_place) in enumerate(day_ranges):
                    stops = [
                        {
                            "place_id": item["place_id"],
                            "arrival_time": f"{9 + stop_index * 3:02}:00",
                            "visit_duration_min": 90,
                            "notes": "Mock route handoff assertion",
                        }
                        for stop_index, item in enumerate(selected[first_place:end_place])
                    ]
                    days.append({
                        "date": f"2027-05-{day_index + 1:02}",
                        "theme": f"文化地点 {day_index + 1} 日",
                        "overview": "只使用 Discovery 明确选择的地点。",
                        "stops": stops,
                        "notes": "课程测试输入。",
                    })
                output = response_model.model_validate({
                    "action": "call_agent",
                    "agent_name": "route_agent",
                    "arguments": {"days": days},
                    "rationale": "Plan all nine Discovery-selected Places across three dates.",
                })
            else:
                output = response_model.model_validate({
                    "action": "finish",
                    "final_result": {"summary": "The selected-place handoff passed review."},
                    "rationale": "Discovery selections, route result, and structured trip requirements passed review.",
                })
        elif response_model is DiscoveryAgentOutput:
            candidates = request.context["candidates"]
            output = response_model.model_validate({
                "selected_place_ids": [item["place_id"] for item in candidates[:9]],
                "explanations": {},
                "summary": "Selected nine of ten supplied Provider candidates.",
            })
        elif response_model is WorkflowReview:
            output = response_model.model_validate({
                "accepted": True,
                "findings": [],
                "checked_tool_invocations": [],
            })
        else:
            raise AssertionError(f"Unexpected schema {response_model.__name__}")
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


def _request() -> TripPlanningRequest:
    return TripPlanningRequest(
        owner_id="phase-3-test",
        destination="长沙",
        destination_city_id="changsha",
        start_date=date(2027, 5, 1),
        end_date=date(2027, 5, 2),
        travelers=2,
        interests=["历史文化", "自然风光"],
        pace="moderate",
        travel_preference="walking",
        must_visit=["岳麓书院"],
    )


def test_ai_trip_api_runs_loop_and_returns_confirmable_multiday_candidate(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    llm = MockTripPlanningLLM()
    places = MockTripPlacesProvider()
    routing = MockTripRoutingProvider()
    runtime = app.state.agent_runtime
    runtime.places_provider = places
    runtime.routing_provider = routing
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm

    with TestClient(app) as client:
        response = client.post("/api/v1/itineraries/ai-plan", json=_request().model_dump(mode="json"))
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["workflow"]["status"] == "awaiting_user_confirmation", {
            "status": result["workflow"].get("status"),
            "loop_status": result["workflow"].get("loop_status"),
            "terminal_reason": result["workflow"].get("terminal_reason"),
            "findings": result["workflow"].get("critic_findings"),
            "executions": [
                {"iteration": item["iteration"], "actor": item["actor"], "action": item["action"], "status": item["status"], "error": item["error_code"], "summary": item["summary"]}
                for item in result["workflow"].get("loop_trace", {}).get("execution_results", [])
            ],
        }
        assert result["workflow"]["loop_status"] == "succeeded"
        assert result["workflow"]["terminal_reason"] == "success"
        assert result["candidate"]["status"] == "candidate"
        assert result["current"]["status"] == "active"
        assert result["current"]["stops"] == []
        assert len(result["candidate"]["daily_plan"]) == 2
        assert len(result["candidate"]["stops"]) == 3
        assert len(result["candidate"]["route_segments"]) == 1
        route_execution = next(
            item for item in result["workflow"]["loop_trace"]["execution_results"]
            if item["actor"] == "route_agent"
        )
        assert len(route_execution["result"]["route_legs"]) == 1
        assert route_execution["result"]["route_legs"][0]["from_place_id"]
        assert route_execution["result"]["route_legs"][0]["to_place_id"]
        assert route_execution["result"]["route_legs"][0]["tool_invocation_id"]
        assert "budget_summary" not in result["candidate"]
        assert not {
            "budget_amount", "currency", "budget_level", "budget_scope",
            "include_tickets", "include_food", "include_transport",
        }.intersection(result["candidate"]["planning_request"] or {})
        assert result["workflow"]["is_mock"] is True
        tool_calls = result["workflow"]["tool_invocations"]
        assert all(call["is_mock"] for call in tool_calls)
        assert all(call["name"] != "calculate_trip_budget" for call in tool_calls)
        assert all(item["is_mock"] for item in result["workflow"]["agent_invocations"])
        assert all(segment["is_mock"] for segment in result["candidate"]["route_segments"])
        assert any(event["event_type"] == "critic_completed" for event in result["workflow"]["loop_trace"]["events"])
        assert llm.critic_count == 1
        critic_request = next(
            request for request in llm.requests
            if request.agent_name == "workflow_critic_agent"
        )
        reviewed_actors = {
            item["actor"] for item in critic_request.context["child_results"]
        }
        assert {"discovery_agent", "route_agent"}.issubset(reviewed_actors)
        super_agent_requests = [request for request in llm.requests if request.agent_name == "super_agent"]
        assert len(super_agent_requests) == 2
        critic_events = [
            event for event in result["workflow"]["loop_trace"]["events"]
            if event["event_type"] == "critic_completed"
        ]
        assert len(critic_events) == 1
        assert critic_events[0]["iteration"] == route_execution["iteration"]
        assert critic_events[0]["status"] == "accepted"
        discovery_contract = super_agent_requests[0].context["context"]["agent_argument_contracts"]["discovery_agent"]
        assert discovery_contract["required"] == ["topics"]
        assert discovery_contract["topics"]["max_items"] == 2
        assert discovery_contract["example"] == {"topics": ["interest_0"]}
        assert super_agent_requests[0].context["context"]["travel_request"]["destination"] == "长沙"
        assert "travel_request" not in super_agent_requests[0].context["loop_state"]["current_context"]
        assert super_agent_requests[0].context["context"]["available_search_topics"]
        first_discovery_progress = super_agent_requests[1].context["loop_state"]["recent_execution_results"][0]["result"]
        assert first_discovery_progress["required_place_ids_found"]
        assert any(
            event["event_type"] == "agent_started"
            and event["agent_name"] == "route_agent"
            and event["iteration"] == 2
            for event in result["workflow"]["loop_trace"]["events"]
        )

        accepted = client.post(
            f"/api/v1/itineraries/{result['candidate']['itinerary_id']}/accept",
            json={"actor_id": "phase-3-test", "expected_revision": result["candidate"]["state_revision"]},
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["version_number"] == result["candidate"]["version_number"]
        assert accepted.json()["daily_plan"] == result["candidate"]["daily_plan"]

    assert len(routing.calls) == 1


def test_ai_trip_does_not_create_candidate_when_critic_structured_output_fails(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))

    class CriticUnavailableLLM(MockTripPlanningLLM):
        async def generate_structured(self, request, response_model):
            if response_model is WorkflowReview:
                raise ProviderError(
                    "openai",
                    ErrorCode.INVALID_PROVIDER_RESPONSE,
                    "The LLM response did not match the required schema.",
                    status_code=502,
                    retryable=False,
                    attempt_count=2,
                )
            return await super().generate_structured(request, response_model)

    llm = CriticUnavailableLLM()
    runtime = app.state.agent_runtime
    runtime.places_provider = MockTripPlacesProvider()
    runtime.routing_provider = MockTripRoutingProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm

    with TestClient(app) as client:
        response = client.post("/api/v1/itineraries/ai-plan", json=_request().model_dump(mode="json"))

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["candidate"] is None
    critic_invocations = [
        item for item in result["workflow"]["agent_invocations"]
        if item["agent_name"] == "workflow_critic_agent"
    ]
    assert critic_invocations
    assert all(item["status"] == "failed" for item in critic_invocations)
    assert all(item["error_code"] == ErrorCode.INVALID_PROVIDER_RESPONSE.value for item in critic_invocations)
    assert result["workflow"]["loop_status"] != "succeeded"


def test_ai_trip_routes_only_nine_discovery_selected_ids_and_critic_gets_request_context(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    llm = NineOfTenPlanningLLM()
    places = TenTripPlacesProvider()
    routing = MockTripRoutingProvider()
    runtime = app.state.agent_runtime
    runtime.places_provider = places
    runtime.routing_provider = routing
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    request = _request().model_copy(update={
        "end_date": date(2027, 5, 3),
        "interests": ["历史文化"],
        "must_visit": [],
        "pace": "packed",
    })

    with TestClient(app) as client:
        response = client.post("/api/v1/itineraries/ai-plan", json=request.model_dump(mode="json"))

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["workflow"]["status"] == "awaiting_user_confirmation"
    assert result["workflow"]["loop_status"] == "succeeded"
    executions = result["workflow"]["loop_trace"]["execution_results"]
    discovery = next(item for item in executions if item["actor"] == "discovery_agent")
    route = next(item for item in executions if item["actor"] == "route_agent")
    provider_ids = {item["place_id"] for item in discovery["result"]["provider_places"]}
    selected_ids = {item["place_id"] for item in discovery["result"]["selected_places"]}
    route_ids = set(route["result"]["place_ids"])
    route_provider_ids = set(route["result"]["provider_place_ids"])

    assert len(provider_ids) == 10
    assert len(selected_ids) == 9
    assert selected_ids.issubset(provider_ids)
    assert route["result"]["discovery_selected_place_ids"] == sorted(selected_ids)
    assert route_ids == selected_ids
    assert route_ids.issubset(provider_ids)
    assert "phase3-ten-9" not in route_provider_ids
    assert len(result["candidate"]["stops"]) == 9
    assert len(routing.calls) == 6
    assert all(segment["is_mock"] for segment in result["candidate"]["route_segments"])
    critic_events = [
        item for item in result["workflow"]["loop_trace"]["events"]
        if item["event_type"] == "critic_completed"
    ]
    assert critic_events[0]["status"] == "accepted"

    route_requests = [item for item in llm.requests if item.agent_name == "super_agent"]
    second_decision = route_requests[1].context["loop_state"]["recent_execution_results"][-1]["result"]
    assert "provider_places" not in second_decision
    assert second_decision["provider_place_count"] == 10
    assert second_decision["unselected_place_count"] == 1
    assert len(second_decision["selected_places"]) == 9
    assert {item["place_id"] for item in second_decision["selected_places"]} == selected_ids
    critic_requests = [item for item in llm.requests if item.agent_name == "workflow_critic_agent"]
    assert critic_requests
    assert "incremental Agent Loop" in critic_requests[0].context["instruction"]
    assert "incremental" in critic_requests[0].context["review_guidance"]
    route_critic_request = next(
        item for item in critic_requests
        if any(child.get("actor") == "route_agent" for child in item.context["child_results"])
    )
    assert route_critic_request.context["planning_context"]["available_search_topics"]
    discovery_evidence = next(
        child for child in route_critic_request.context["child_results"]
        if child.get("actor") == "discovery_agent"
    )
    assert len(discovery_evidence["result"]["provider_places"]) == 10
    assert len(discovery_evidence["result"]["selected_places"]) == 9
    assert "address" not in discovery_evidence["result"]["provider_places"][0]
    for critic_request in critic_requests:
        planning_context = critic_request.context["planning_context"]
        assert planning_context["travel_request"]["destination"] == "长沙"
        assert planning_context["travel_request"]["start_date"] == "2027-05-01"
        assert planning_context["travel_request"]["end_date"] == "2027-05-03"
        assert planning_context["travel_request"]["pace"] == "packed"
        assert planning_context["daily_stop_cap"] == 5
        assert planning_context["available_search_topics"] == [{"id": "interest_0", "interest": "历史文化"}]


def test_ai_trip_rejects_unselected_tenth_provider_place_before_route_tool(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    llm = NineOfTenPlanningLLM(include_unselected_route_place=True)
    routing = MockTripRoutingProvider()
    runtime = app.state.agent_runtime
    runtime.places_provider = TenTripPlacesProvider()
    runtime.routing_provider = routing
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    request = _request().model_copy(update={
        "end_date": date(2027, 5, 3),
        "interests": ["历史文化"],
        "must_visit": [],
        "pace": "packed",
    })

    with TestClient(app) as client:
        response = client.post("/api/v1/itineraries/ai-plan", json=request.model_dump(mode="json"))

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["workflow"]["status"] == "planning_failed"
    assert result["candidate"] is None
    executions = result["workflow"]["loop_trace"]["execution_results"]
    route_rejection = next(item for item in executions if item["actor"] == "route_agent")
    assert route_rejection["status"] == "rejected"
    assert route_rejection["error_code"] == "invalid_agent_arguments"
    assert len(route_rejection["result"]["route_place_ids_received"]) == 10
    assert "internal Provider Place evidence" in route_rejection["summary"]
    assert route_rejection["result"]["route_place_ids_received"][-1] == "phase3-ten-9"
    assert len(routing.calls) == 0
    assert len(result["workflow"]["tool_invocations"]) == 1
    assert result["workflow"]["tool_invocations"][0]["name"] == "search_travel_places"
    assert result["workflow"]["loop_status"] == "failed"
    critic_requests = [item for item in llm.requests if item.agent_name == "workflow_critic_agent"]
    route_review = next(
        item for item in critic_requests
        if any(child.get("actor") == "route_agent" for child in item.context["child_results"])
    )
    assert route_review.context["planning_context"]["travel_request"]["destination"] == "长沙"


def test_ai_trip_rejects_undeclared_topic_before_poi_tool(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    llm = NineOfTenPlanningLLM(invalid_topic=True)
    runtime = app.state.agent_runtime
    runtime.places_provider = TenTripPlacesProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    request = _request().model_copy(update={"interests": ["历史文化"], "must_visit": []})

    with TestClient(app) as client:
        response = client.post("/api/v1/itineraries/ai-plan", json=request.model_dump(mode="json"))

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["workflow"]["status"] == "planning_failed"
    assert result["candidate"] is None
    discovery_rejection = next(
        item for item in result["workflow"]["loop_trace"]["execution_results"]
        if item["actor"] == "discovery_agent"
    )
    assert discovery_rejection["status"] == "rejected"
    assert discovery_rejection["error_code"] == "invalid_agent_arguments"
    assert "available_search_topics" in discovery_rejection["summary"]
    assert result["workflow"]["tool_invocations"] == []
    critic_request = next(item for item in llm.requests if item.agent_name == "workflow_critic_agent")
    topics = critic_request.context["planning_context"]["available_search_topics"]
    assert topics == [{"id": "interest_0", "interest": "历史文化"}]


def test_ai_trip_fails_clearly_if_discovery_selected_id_has_no_provider_record(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    llm = NineOfTenPlanningLLM()
    runtime = app.state.agent_runtime
    runtime.places_provider = TenTripPlacesProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm

    with TestClient(app) as client:
        original_builder = runtime.build_trip_planning_workflow
        def build_with_invalid_discovery(session):
            workflow = original_builder(session)
            original_analyze = workflow.discovery_agent.analyze

            async def select_missing_place(candidates, context, *, instruction):
                execution = await original_analyze(candidates, context, instruction=instruction)
                invalid_output = execution.output.model_copy(update={
                    "selected_place_ids": ["internal-place-without-provider-record"],
                })
                return execution.__class__(
                    output=invalid_output,
                    provider_name=execution.provider_name,
                    model_name=execution.model_name,
                    duration_ms=execution.duration_ms,
                    attempts=execution.attempts,
                    is_mock=execution.is_mock,
                    skills=execution.skills,
                )

            workflow.discovery_agent.analyze = select_missing_place
            return workflow
        runtime.build_trip_planning_workflow = build_with_invalid_discovery
        request = _request().model_copy(update={"interests": ["历史文化"], "must_visit": []})
        response = client.post("/api/v1/itineraries/ai-plan", json=request.model_dump(mode="json"))

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["workflow"]["status"] == "planning_failed"
    assert result["candidate"] is None
    discovery_execution = next(
        item for item in result["workflow"]["loop_trace"]["execution_results"]
        if item["actor"] == "discovery_agent"
    )
    assert discovery_execution["status"] == "failed"
    assert "without Provider evidence" in discovery_execution["summary"]


def test_route_id_validation_keeps_internal_provider_and_selected_sets_separate() -> None:
    internal_ids = [f"internal-place-{index}" for index in range(10)]
    provider_evidence = {place_id: object() for place_id in internal_ids}
    selected_ids = set(internal_ids[:9])

    _validate_route_place_ids(internal_ids[:9], provider_evidence, selected_ids)

    with pytest.raises(AgentActionInputError, match="selected_places"):
        _validate_route_place_ids(internal_ids, provider_evidence, selected_ids)

    with pytest.raises(AgentActionInputError, match="internal Provider Place evidence"):
        _validate_route_place_ids(["provider-place-0"], provider_evidence, selected_ids)


def test_required_place_matching_prefers_exact_name_and_ignores_related_facilities() -> None:
    def place(place_id: str, name: str, address: str | None = None):
        return type("Place", (), {"id": place_id, "name": name, "address": address})()

    assert AITripPlanningWorkflow._required_match_rank(place("exact", "岳麓山"), "岳麓山") == 0
    assert AITripPlanningWorkflow._required_match_rank(place("area", "岳麓山风景名胜区"), "岳麓山") == 1
    assert AITripPlanningWorkflow._required_match_rank(place("cable", "岳麓山索道"), "岳麓山") is None
    assert AITripPlanningWorkflow._required_match_rank(place("nearby", "岳麓山附近停车场", "岳麓山"), "岳麓山") is None


def test_required_place_resolution_selects_one_confirmed_id_and_augments_discovery_selection() -> None:
    exact = type("Place", (), {"id": "exact", "name": "岳麓山", "address": None})()
    related = type("Place", (), {"id": "related", "name": "岳麓山索道", "address": None})()
    resolved, unresolved = AITripPlanningWorkflow._resolve_required_places(
        ["must_visit_0"],
        {"must_visit_0": {"required_place": "岳麓山"}},
        {"must_visit_0": [related, exact]},
    )
    assert resolved == {"exact"}
    assert unresolved == set()
    assert AITripPlanningWorkflow._include_required_selected_ids(["optional"], resolved) == ["optional", "exact"]


def test_required_place_resolution_marks_ambiguous_provider_evidence_unresolved() -> None:
    candidates = [
        type("Place", (), {"id": "first", "name": "岳麓山风景区", "address": None})(),
        type("Place", (), {"id": "second", "name": "岳麓山景区", "address": None})(),
    ]
    resolved, unresolved = AITripPlanningWorkflow._resolve_required_places(
        ["must_visit_0"],
        {"must_visit_0": {"required_place": "岳麓山"}},
        {"must_visit_0": candidates},
    )
    assert resolved == set()
    assert unresolved == {"must_visit_0"}


def test_ai_trip_api_rejects_removed_budget_inputs(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    payload = _request().model_dump(mode="json") | {"budget_amount": 3000, "currency": "CNY"}

    with TestClient(app) as client:
        response = client.post("/api/v1/itineraries/ai-plan", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_rejecting_initial_ai_candidate_keeps_empty_active_baseline(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    runtime = app.state.agent_runtime
    llm = MockTripPlanningLLM()
    runtime.places_provider = MockTripPlacesProvider()
    runtime.routing_provider = MockTripRoutingProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    with TestClient(app) as client:
        result = client.post("/api/v1/itineraries/ai-plan", json=_request().model_dump(mode="json")).json()
        rejected = client.post(
            f"/api/v1/itineraries/{result['candidate']['itinerary_id']}/reject",
            json={"actor_id": "phase-3-test", "expected_revision": result["candidate"]["state_revision"]},
        )
        assert rejected.status_code == 200
        assert rejected.json()["version_number"] == result["current"]["version_number"]
        assert rejected.json()["stops"] == []


def test_non_walking_plan_does_not_fabricate_route_segments(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    runtime = app.state.agent_runtime
    llm = MockTripPlanningLLM()
    runtime.places_provider = MockTripPlacesProvider()
    runtime.routing_provider = MockTripRoutingProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    payload = _request().model_copy(update={"travel_preference": "public_transport"}).model_dump(mode="json")
    with TestClient(app) as client:
        result = client.post("/api/v1/itineraries/ai-plan", json=payload).json()
        assert result["candidate"]["route_segments"] == []
        assert result["candidate"]["daily_plan"][0]["route_support"] == "unsupported_transport"
        assert result["workflow"]["unsupported_transport"] is True


def test_empty_provider_search_does_not_create_a_trip_or_candidate(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    runtime = app.state.agent_runtime
    llm = MockTripPlanningLLM()
    runtime.places_provider = EmptyTripPlacesProvider()
    runtime.routing_provider = MockTripRoutingProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    with TestClient(app) as client:
        result = client.post("/api/v1/itineraries/ai-plan", json=_request().model_dump(mode="json")).json()
        assert result["workflow"]["status"] == "planning_failed"
        assert result["candidate"] is None
        assert result["workflow"]["loop_status"] == "failed"
        with app.state.session_factory() as session:
            assert session.query(Trip).count() == 0
