"""Phase 5 revision workflows with explicit local Mock Providers."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from city_quest.agents.schemas import (
    ItineraryRevisionIntent,
    SuperAgentDecision,
    WorkflowReview,
)
from city_quest.core.config import Settings
from city_quest.domain.coordinates import CoordinateSystem, GeoPoint
from city_quest.domain.itinerary import InitialItineraryInput, VersionStatus
from city_quest.domain.places import PlaceCategory, PlaceData, PlaceSourceType
from city_quest.main import create_app
from city_quest.providers.contracts import Coordinates, RouteResponse, RouteStep
from city_quest.providers.contracts import NearbyPlacesResponse, PlaceResult, PlaceSearchRequest
from city_quest.agents.discovery import DiscoveryAgentOutput
from city_quest.agents.itinerary_modifications import ItineraryRevisionWorkflow
from city_quest.providers.contracts import LLMCallRecord, LLMGenerationResult
from city_quest.providers.llm.base import ResponseT
from city_quest.services.itineraries import ItineraryService
from city_quest.services.places import PlaceService
from city_quest.domain.trip_planning import PlannedDayInput


class ExplicitMockRoutingProvider:
    name = "phase_5_explicit_mock_routing"
    is_mock = True

    def __init__(self):
        self.calls = []

    async def calculate_route(self, request, *, request_id=None, correlation_id=None):
        self.calls.append(request)
        geometry = [request.origin, request.destination]
        return RouteResponse(
            origin=request.origin,
            destination=request.destination,
            travel_mode="walking",
            distance_m=225,
            duration_s=180,
            geometry=geometry,
            geometry_status="available",
            segments=[RouteStep(
                sequence_number=1,
                instruction="Explicit Mock route used by a test.",
                distance_m=225,
                duration_s=180,
                geometry=geometry,
            )],
            provider_name=self.name,
            route_status="available",
            is_mock=True,
        )


class RevisionMockLLM:
    name = "phase_5_explicit_mock_llm"
    is_mock = True

    def __init__(self):
        self.requests = []
        self.first_decision = True
        self.revision_kind = "remove"
        self.critic_reject_once = False
        self.critic_count = 0

    async def generate_structured(self, request, response_model: type[ResponseT]):
        self.requests.append(request)
        if response_model is SuperAgentDecision:
            if request.agent_name != "super_agent":
                raise AssertionError(f"Unexpected decision agent {request.agent_name}")
            if self.first_decision:
                self.first_decision = False
                context = request.context["context"]
                if self.revision_kind == "add":
                    output = response_model.model_validate({
                        "action": "call_agent",
                        "agent_name": "discovery_agent",
                        "arguments": {"keywords": "适合拍照的公园"},
                        "rationale": "Search Provider places that fit the requested addition.",
                        "revision_intent": {
                            "modification_type": "add_stop",
                            "search_keywords": "适合拍照的公园",
                            "must_preserve_place_ids": [item["place_id"] for item in context["stops"]],
                            "original_request": context["user_request"],
                        },
                    })
                    return self._result(output)
                target_id = context["stops"][-1]["place_id"]
                plan_days = context["daily_plan"]
                days = []
                for day in plan_days:
                    day_input = {key: day[key] for key in ("date", "theme", "overview", "notes") if key in day}
                    day_input["stops"] = [stop for stop in day.get("stops", []) if stop["place_id"] != target_id]
                    days.append(day_input)
                if not days or not any(day["stops"] for day in days):
                    raise AssertionError("Test plan must retain at least one stop")
                output = response_model.model_validate({
                    "action": "call_agent",
                    "agent_name": "route_agent",
                    "arguments": {"days": days, "user_removed_place_ids": [target_id]},
                    "rationale": "The user explicitly requested removal of this stop.",
                    "revision_intent": {
                        "modification_type": "remove_stop",
                        "target_place_ids": [target_id],
                        "must_preserve_place_ids": [item["place_id"] for item in context["stops"][:-1]],
                        "original_request": context["user_request"],
                    },
                })
            else:
                results = request.context["loop_state"]["recent_execution_results"]
                route_done = any(item["actor"] == "route_agent" and item["status"] == "succeeded" for item in results)
                discovery_done = next((item for item in reversed(results) if item["actor"] == "discovery_agent" and item["status"] == "succeeded"), None)
                if self.revision_kind == "add" and discovery_done and not route_done:
                    context = request.context["context"]
                    days = [{key: day[key] for key in ("date", "theme", "overview", "notes", "stops") if key in day}
                            for day in context["daily_plan"]]
                    discovered = discovery_done["result"]["selected_place_ids"][0]
                    days[0]["stops"].append({
                        "place_id": discovered, "arrival_time": "13:00",
                        "visit_duration_min": 60, "notes": "根据用户要求新增",
                    })
                    output = response_model.model_validate({
                        "action": "call_agent",
                        "agent_name": "route_agent",
                        "arguments": {"days": days, "user_removed_place_ids": []},
                        "rationale": "Add only the Discovery Agent selected Provider place.",
                    })
                elif route_done:
                    output = response_model.model_validate({
                        "action": "finish",
                        "final_result": {"summary": "The requested itinerary revision passed review."},
                        "rationale": "The user request was applied and reviewed.",
                    })
                else:
                    raise AssertionError("The Loop requested an unexpected action")
        elif response_model is WorkflowReview:
            self.critic_count += 1
            rejected = self.critic_reject_once and self.critic_count == 1
            output = response_model.model_validate({
                "accepted": not rejected,
                "findings": ["Recheck the requested stop order against the user instruction."] if rejected else [],
                "checked_tool_invocations": [],
            })
        elif response_model is DiscoveryAgentOutput:
            candidates = request.context["candidates"]
            output = response_model.model_validate({
                "selected_place_ids": [item["place_id"] for item in candidates[:1]],
                "explanations": {},
                "summary": "Selected only a Provider-backed place returned to the Discovery Agent.",
            })
        else:
            raise AssertionError(f"Unexpected schema {response_model.__name__}")
        return self._result(output)

    def _result(self, output):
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
    name = "phase_5_explicit_mock_places"
    is_mock = True

    async def search_places(self, request: PlaceSearchRequest, *, request_id=None, correlation_id=None):
        return NearbyPlacesResponse(
            places=[PlaceResult(
                provider_place_id="phase-5-new-provider-id",
                name="Mock Photo Park",
                category="公园",
                city_name=request.city,
                coordinates=Coordinates(longitude=112.91, latitude=28.20, coordinate_system="WGS84"),
                source_name="Explicit Phase 5 test Provider",
                source_type="demo",
                is_mock=True,
            )],
            provider_name=self.name,
            source_type="demo",
            is_mock=True,
        )

    async def calculate_route(self, request, *, request_id=None, correlation_id=None):
        raise AssertionError("Places Provider does not calculate routes")


def _create_app(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    app.state.agent_runtime.routing_provider = ExplicitMockRoutingProvider()
    return app


def _create_itinerary(app, *, count=3, selected_count=2):
    runtime = app.state.agent_runtime
    with app.state.session_factory() as session:
        places = PlaceService(session)
        place_ids = []
        for index in range(count):
            place = places.upsert(PlaceData(
                name=f"Phase 5 场景地点 {index + 1}",
                city_id="changsha",
                category=PlaceCategory.CULTURAL_SITE,
                provider_name="phase_5_explicit_mock_places",
                provider_place_id=f"phase-5-{uuid4()}",
                source_name="Phase 5 explicit fixture",
                source_type=PlaceSourceType.DEMO,
                coordinates=GeoPoint(
                    longitude=112.9 + index * 0.001,
                    latitude=28.2,
                    coordinate_system=CoordinateSystem.WGS84,
                ),
            ))
            place_ids.append(place.place.id)
        itinerary = ItineraryService(session).create_trip(
            owner_id="phase-5-user",
            city_id="changsha",
            title="Phase 5 修改测试",
            selected_place_ids=place_ids[:selected_count],
            travel_mode="walking",
        )
        return itinerary, place_ids


def _day(place_ids: list[str], date_value="2027-08-01") -> list[PlannedDayInput]:
    return [PlannedDayInput(
        date=date.fromisoformat(date_value),
        theme="长沙漫步",
        overview="用户选定地点的日程。",
        stops=[{
            "place_id": place_id,
            "arrival_time": f"{9 + index:02d}:00",
            "visit_duration_min": 45,
            "notes": "用户手动安排",
        } for index, place_id in enumerate(place_ids)],
    )]


def test_ai_revision_normalizes_discovery_query_shapes_and_uses_structured_keyword():
    assert ItineraryRevisionWorkflow._discovery_keywords(
        {"destination": "长沙", "query": ["洋湖公园"]},
        {"search_keywords": "洋湖公园"},
    ) == "洋湖公园"
    assert ItineraryRevisionWorkflow._discovery_keywords(
        {"query": ["洋湖公园"]},
        {},
    ) == "洋湖公园"


def test_ai_revision_resolves_only_explicitly_named_removal_targets():
    stops = [
        SimpleNamespace(place_id="museum-id", place_name="湖南省地质博物馆"),
        SimpleNamespace(place_id="park-id", place_name="洋湖公园"),
    ]
    assert ItineraryRevisionWorkflow._explicitly_requested_removal_ids(
        "把第二天的湖南省地质博物馆替换为洋湖公园", stops,
    ) == {"museum-id"}
    assert ItineraryRevisionWorkflow._explicitly_requested_removal_ids(
        "保留湖南省地质博物馆并增加洋湖公园", stops,
    ) == set()


def test_ai_revision_restores_omitted_existing_dates_from_base_plan():
    first_day = _day(["place-1"], "2027-08-01")[0]
    second_day = _day(["place-2", "place-3"], "2027-08-02")[0]
    normalized = ItineraryRevisionWorkflow._normalize_route_days(
        [{
            "date": "2027-08-02",
            "stops": [{
                "place_id": "place-2",
                "arrival_time": "09:00",
                "visit_duration_min": 45,
                "notes": "替换目标",
            }],
        }],
        [first_day, second_day],
    )
    assert [day.date.isoformat() for day in normalized] == ["2027-08-01", "2027-08-02"]
    assert [stop.place_id for stop in normalized[0].stops] == ["place-1"]
    assert [stop.place_id for stop in normalized[1].stops] == ["place-2"]


def test_ai_revision_requires_provider_legs_only_for_walking_plans():
    daily_plan = [{
        "stops": [{"place_id": "place-1"}, {"place_id": "place-2"}],
    }]
    assert ItineraryRevisionWorkflow._expected_route_pairs(daily_plan, "walking") == [
        ("place-1", "place-2"),
    ]
    assert ItineraryRevisionWorkflow._expected_route_pairs(daily_plan, "public_transport") == []


def test_manual_revision_adds_reorders_and_waits_for_acceptance(migrated_database):
    app = _create_app(migrated_database)
    current, place_ids = _create_itinerary(app, count=3, selected_count=2)
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "days": [day.model_dump(mode="json") for day in _day([place_ids[1], place_ids[0], place_ids[2]])],
    }

    with TestClient(app) as client:
        response = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/manual", json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["workflow"]["status"] == "awaiting_user_confirmation"
        assert result["workflow"]["route_provider_is_mock"] is True
        assert result["current"]["version_number"] == current.version_number
        assert result["candidate"]["status"] == "candidate"
        assert [stop["place_id"] for stop in result["candidate"]["stops"]] == [place_ids[1], place_ids[0], place_ids[2]]
        assert result["change"]["added_place_ids"] == [place_ids[2]]
        assert len(result["candidate"]["route_segments"]) == 2

        replacement_body = {
            "actor_id": "phase-5-user",
            "expected_revision": result["candidate"]["state_revision"],
            "base_version_number": result["candidate"]["version_number"],
            "days": [day.model_dump(mode="json") for day in _day([place_ids[0], place_ids[1], place_ids[2]])],
        }
        replacement = client.post(
            f"/api/v1/itineraries/{current.itinerary_id}/revisions/manual",
            json=replacement_body,
        )
        assert replacement.status_code == 200, replacement.text
        replacement_result = replacement.json()
        assert replacement_result["candidate"]["version_number"] > result["candidate"]["version_number"]
        assert replacement_result["workflow"]["replacing_candidate"] is True
        assert replacement_result["current"]["version_number"] == current.version_number
        assert set(replacement_result["change"]["moved_place_ids"]) == {place_ids[0], place_ids[1]}

        active = client.get(f"/api/v1/itineraries/{current.itinerary_id}").json()
        assert active["version_number"] == current.version_number
        accepted = client.post(
            f"/api/v1/itineraries/{current.itinerary_id}/accept",
            json={"actor_id": "phase-5-user", "expected_revision": replacement_result["candidate"]["state_revision"]},
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["version_number"] == replacement_result["candidate"]["version_number"]


def test_manual_removal_of_locked_stop_is_rejected(migrated_database):
    app = _create_app(migrated_database)
    current, place_ids = _create_itinerary(app, count=2)
    with app.state.session_factory() as session:
        current = ItineraryService(session).set_stop_locked(
            current.itinerary_id, place_ids[1], locked=True, expected_revision=current.state_revision,
        )
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "days": [day.model_dump(mode="json") for day in _day([place_ids[0]])],
    }

    with TestClient(app) as client:
        response = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/manual", json=body)
        assert response.status_code == 422
        active = client.get(f"/api/v1/itineraries/{current.itinerary_id}").json()
        assert active["version_number"] == current.version_number
        assert len(active["stops"]) == 2


def test_manual_removal_of_user_selected_stop_is_explicit_and_candidate_only(migrated_database):
    app = _create_app(migrated_database)
    current, place_ids = _create_itinerary(app, count=2, selected_count=2)
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "days": [day.model_dump(mode="json") for day in _day([place_ids[0]])],
    }

    with TestClient(app) as client:
        response = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/manual", json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["change"]["removed_place_ids"] == [place_ids[1]]
        assert result["workflow"]["status"] == "awaiting_user_confirmation"
        assert result["current"]["version_number"] == current.version_number
        active = client.get(f"/api/v1/itineraries/{current.itinerary_id}").json()
        assert [stop["place_id"] for stop in active["stops"]] == place_ids

        rejected = client.post(
            f"/api/v1/itineraries/{current.itinerary_id}/reject",
            json={"actor_id": "phase-5-user", "expected_revision": result["candidate"]["state_revision"]},
        )
        assert rejected.status_code == 200, rejected.text
        assert [stop["place_id"] for stop in rejected.json()["stops"]] == place_ids


def test_new_manual_edit_must_name_the_pending_candidate_base(migrated_database):
    app = _create_app(migrated_database)
    current, place_ids = _create_itinerary(app, count=3, selected_count=3)
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "days": [day.model_dump(mode="json") for day in _day(place_ids[:2])],
    }

    with TestClient(app) as client:
        first = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/manual", json=body)
        assert first.status_code == 200, first.text
        stale_base = dict(body, expected_revision=first.json()["candidate"]["state_revision"])
        second = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/manual", json=stale_base)
        assert second.status_code == 409


def test_ai_revision_uses_super_agent_loop_and_candidate_versions(migrated_database):
    app = _create_app(migrated_database)
    current, place_ids = _create_itinerary(app, count=3, selected_count=3)
    runtime = app.state.agent_runtime
    llm = RevisionMockLLM()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "instruction": f"删除地点 {place_ids[2]}，保留其他地点。",
    }

    with TestClient(app) as client:
        response = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/ai", json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["workflow"]["status"] == "awaiting_user_confirmation"
        assert result["workflow"]["loop_status"] == "succeeded"
        assert result["workflow"]["revision_intent"]["modification_type"] == "remove_stop"
        assert result["workflow"]["is_mock"] is True
        assert any(item["actor"] == "route_agent" and item["status"] == "succeeded" for item in result["workflow"]["loop_trace"]["execution_results"])
        assert result["change"]["removed_place_ids"] == [place_ids[2]]
        assert result["current"]["version_number"] == current.version_number
        assert result["candidate"]["status"] == "candidate"


def test_ai_revision_searches_provider_before_adding_a_place(migrated_database):
    app = _create_app(migrated_database)
    current, place_ids = _create_itinerary(app)
    runtime = app.state.agent_runtime
    llm = RevisionMockLLM()
    llm.revision_kind = "add"
    llm.critic_reject_once = True
    runtime.places_provider = ExplicitMockPlacesProvider()
    runtime.provider = llm
    runtime.orchestrator.tool_agent.provider = llm
    runtime.orchestrator.critic_agent.provider = llm
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "instruction": "增加一个适合拍照的地方。",
    }

    with TestClient(app) as client:
        response = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/ai", json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["workflow"]["status"] == "awaiting_user_confirmation"
        assert result["workflow"]["revision_intent"]["modification_type"] == "add_stop"
        assert any(item["actor"] == "discovery_agent" and item["status"] == "succeeded" for item in result["workflow"]["loop_trace"]["execution_results"])
        added = result["change"]["added_place_ids"]
        assert len(added) == 1
        assert result["workflow"]["is_mock"] is True
        assert all(place_id in [item["place_id"] for item in result["candidate"]["stops"]] for place_id in place_ids[:2])
        superagent_requests = [item for item in llm.requests if item.agent_name == "super_agent"]
        assert superagent_requests[1].context["loop_state"]["critic_findings"] == [
            "Recheck the requested stop order against the user instruction."
        ]


def test_ai_revision_loop_failure_does_not_create_a_candidate(migrated_database):
    app = create_app(Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{migrated_database.as_posix()}",
        llm_provider="none",
        places_provider="none",
        routing_provider="none",
    ))
    current, _ = _create_itinerary(app)
    body = {
        "actor_id": "phase-5-user",
        "expected_revision": current.state_revision,
        "base_version_number": current.version_number,
        "instruction": "请把第二天安排得轻松一些。",
    }

    with TestClient(app) as client:
        response = client.post(f"/api/v1/itineraries/{current.itinerary_id}/revisions/ai", json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["workflow"]["status"] == "revision_failed"
        assert result["workflow"]["terminal_reason"] == "provider_not_configured"
        assert result["candidate"] is None
        assert result["current"]["version_number"] == current.version_number
