"""AI-led initial trip planning through the shared bounded Super Agent Loop."""

from __future__ import annotations

from datetime import timedelta
from time import perf_counter
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from city_quest.agents.discovery import DiscoveryAgent
from city_quest.agents.routes import ItinerarySuperAgent, RouteAgent
from city_quest.agents.runtime import AgentActionInputError, AgentExecutionContext
from city_quest.agents.schemas import AgentLoopChildResult, AgentLoopStatus, AgentTask
from city_quest.domain.catalog import PlaceSearchInput
from city_quest.domain.discovery import DiscoveryCandidate
from city_quest.domain.itinerary import ItineraryChangeSummary, ItineraryWorkflowResult
from city_quest.domain.places import PlaceRecord, normalize_place_name
from city_quest.domain.trip_planning import PlannedDayInput, TripPlanningRequest
from city_quest.providers.contracts import NearbyPlacesResponse, PlaceSearchRequest
from city_quest.services.itineraries import ItineraryService
from city_quest.services.place_search import PlaceSearchService
from city_quest.services.places import PlaceService
from city_quest.tools.registry import (
    ToolDefinition,
    ToolExecutionContext,
    ToolRegistry,
)


class TravelPlaceSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keywords: str = Field(min_length=1, max_length=120)
    city: str = Field(min_length=1, max_length=100)
    limit: int = Field(default=10, ge=1, le=10)


class RoutePlanDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: list[PlannedDayInput] = Field(min_length=1, max_length=14)


class DiscoveryAgentCallInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topics: list[str] = Field(min_length=1, max_length=2)


TOPIC_HINTS = {
    "history": "历史文化 景点",
    "culture": "历史文化 景点",
    "nature": "自然风光 景点",
    "museum": "博物馆",
    "architecture": "历史建筑",
    "food": "特色美食",
    "shopping": "购物 街区",
    "entertainment": "娱乐 景点",
    "family": "亲子 活动",
    "outdoor": "户外 景点",
}


class AITripPlanningWorkflow:
    """Bind discovery search, Discovery Agent, Route Agent, Critic, and E1 writes."""

    MAX_SEARCH_CALLS = 6
    SEARCH_RESULT_LIMIT = 10

    def __init__(self, session: Session, runtime) -> None:
        self.session = session
        self.runtime = runtime
        self.registry: ToolRegistry = runtime.registry
        self.places = PlaceService(session)
        self.search_service = PlaceSearchService(session, runtime.places_provider)
        self.discovery_agent = DiscoveryAgent(runtime.provider, runtime.skills)
        self.itinerary_service = ItineraryService(session)
        self.itinerary_workflow: ItinerarySuperAgent = runtime.build_itinerary_workflow(session)
        self.route_agent: RouteAgent = self.itinerary_workflow.route_agent
        self._register_search_tool(runtime.places_provider)

    async def run(
        self,
        request: TripPlanningRequest,
        *,
        request_id: str,
        correlation_id: str,
    ) -> ItineraryWorkflowResult:
        task_id = __import__("uuid").uuid4().hex
        available_topics = self._available_topics(request)
        provider_places: dict[str, PlaceRecord] = {}
        searched_topics: set[str] = set()
        required_place_ids: set[str] = set()
        required_topics_found: set[str] = set()
        required_candidates: dict[str, list[PlaceRecord]] = {}
        discovery_selected_ids: set[str] = set()
        search_call_count = 0
        route_holder: dict[str, Any] = {}

        async def discover(arguments: dict[str, Any], context: AgentExecutionContext) -> AgentLoopChildResult:
            nonlocal search_call_count
            started = perf_counter()
            try:
                call_input = DiscoveryAgentCallInput.model_validate(arguments)
            except ValidationError as error:
                raise AgentActionInputError(
                    "Pass Discovery Agent arguments as {\"topics\": [topic_id, ...]} with one or two topic IDs."
                ) from error
            topics = call_input.topics
            if len(topics) != len(set(topics)):
                raise AgentActionInputError("Discovery Agent topic IDs must be unique.")
            if any(topic not in available_topics for topic in topics):
                raise AgentActionInputError(
                    "Discovery Agent topics must be copied from the available_search_topics IDs."
                )
            if any(topic in searched_topics for topic in topics):
                raise AgentActionInputError("Each declared search topic can be requested only once per planning task.")
            if search_call_count + len(topics) > self.MAX_SEARCH_CALLS:
                raise AgentActionInputError("The bounded travel POI search limit has been reached.")

            candidates: list[DiscoveryCandidate] = []
            tools_used = []
            for topic in topics:
                topic_data = available_topics[topic]
                keywords = self._search_keywords(request.destination, topic_data)
                tool_result = await self.registry.execute(
                    "search_travel_places",
                    {
                        "keywords": keywords,
                        "city": request.destination,
                        "limit": self.SEARCH_RESULT_LIMIT,
                    },
                    ToolExecutionContext(
                        task_id=context.task_id,
                        request_id=context.request_id,
                        correlation_id=context.correlation_id,
                        actor=self.discovery_agent.name,
                        permissions={"places:search"},
                    ),
                )
                raw_response: NearbyPlacesResponse = tool_result.output  # type: ignore[assignment]
                normalized = self.search_service.persist_results(
                    PlaceSearchInput(
                        keywords=keywords,
                        city_id=request.destination_city_id,
                        city_name=request.destination,
                        limit=self.SEARCH_RESULT_LIMIT,
                    ),
                    raw_response,
                )
                search_call_count += 1
                searched_topics.add(topic)
                tools_used.append(tool_result.record.model_dump(mode="json"))
                for item in normalized.places:
                    place = item.place
                    provider_places[place.id] = place
                    candidate = DiscoveryCandidate(
                        place_id=place.id,
                        provider_place_id=place.provider_place_id,
                        name=place.name,
                        coordinates=place.coordinates,
                        source_name=place.source_name,
                        is_mock=item.is_mock,
                    )
                    candidates.append(candidate)
                    required_text = topic_data.get("required_place")
                    if required_text:
                        required_candidates.setdefault(topic, []).append(place)

            unique_candidates = list({item.place_id: item for item in candidates}.values())
            resolved_required_ids, unresolved_required_topics = self._resolve_required_places(
                topics,
                available_topics,
                required_candidates,
            )
            if unresolved_required_topics:
                unresolved_text = ", ".join(
                    f"{topic}={available_topics[topic].get('required_place', topic)}"
                    for topic in unresolved_required_topics
                )
                raise AgentActionInputError(
                    "No unique Provider-backed place could be confirmed for required location(s): "
                    f"{unresolved_text}. The plan cannot continue without verified must-visit evidence."
                )
            required_place_ids.update(resolved_required_ids)
            required_topics_found.update(
                topic for topic in topics if topic in required_candidates and topic not in unresolved_required_topics
            )
            analyzed = await self.discovery_agent.analyze(
                unique_candidates,
                context,
                instruction=(
                    "Filter only the supplied Provider results for this user's trip. Return only IDs in the evidence. "
                    f"Structured trip requirements: {request.model_dump(mode='json')}. "
                    f"Available system-approved search topic IDs: {list(available_topics)}. "
                    f"Topic IDs used for this Provider search: {topics}. "
                    f"Confirmed required internal Place IDs: {sorted(resolved_required_ids)}. "
                    "Every confirmed required Place ID must be included in selected_place_ids. "
                    "Do not invent places, facts, ratings, hours, or coordinates."
                ),
            )
            output = analyzed.output
            selected_place_ids = list(dict.fromkeys(output.selected_place_ids))
            missing_selected_ids = set(selected_place_ids) - set(provider_places)
            if missing_selected_ids:
                raise RuntimeError("Discovery Agent selected a Place ID without Provider evidence.")
            selected_place_ids = self._include_required_selected_ids(
                selected_place_ids,
                resolved_required_ids,
            )
            discovery_selected_ids.update(selected_place_ids)
            provider_place_evidence = [
                self._place_evidence(provider_places[place_id])
                for place_id in dict.fromkeys(item.place_id for item in unique_candidates)
            ]
            selected_place_evidence = [
                self._place_evidence(provider_places[place_id])
                for place_id in selected_place_ids
            ]
            return AgentLoopChildResult(
                summary=(
                    f"Discovery Agent searched {len(topics)} user-approved topics and returned "
                    f"{len(unique_candidates)} unique Provider places and selected "
                    f"{len(selected_place_ids)} of them for itinerary planning."
                ),
                result={
                    "topics": topics,
                    "provider_places": provider_place_evidence,
                    "selected_places": selected_place_evidence,
                    "selected_place_ids": selected_place_ids,
                    "explanations": output.explanations,
                    "required_place_ids_found": sorted(resolved_required_ids),
                    "confirmed_required_place_ids": sorted(resolved_required_ids),
                    "provider_name": raw_response.provider_name,
                    "is_mock": raw_response.is_mock,
                },
                provider_name=analyzed.provider_name,
                model_name=analyzed.model_name,
                duration_ms=(perf_counter() - started) * 1000,
                attempts=analyzed.attempts,
                is_mock=analyzed.is_mock or any(record["is_mock"] for record in tools_used),
                loaded_skills=[
                    {"name": skill.metadata.name, "version": skill.metadata.version}
                    for skill in analyzed.skills
                ],
            )

        async def route(arguments: dict[str, Any], context: AgentExecutionContext) -> AgentLoopChildResult:
            try:
                proposal = RoutePlanDecisionInput.model_validate(arguments)
            except ValidationError as error:
                details = "; ".join(
                    f"{'.'.join(str(part) for part in item.get('loc', []))}: {item.get('msg', 'invalid')}"
                    for item in error.errors()[:4]
                )
                raise AgentActionInputError(
                    "Route Agent arguments must contain a valid dated days plan using selected Place IDs. "
                    f"Expected days[].date/theme/overview/stops/notes and stops[].place_id/arrival_time/"
                    f"visit_duration_min/notes. Validation details: {details}"
                ) from error
            expected_dates = [
                request.start_date + timedelta(days=index)
                for index in range(request.day_count)
            ]
            if [day.date for day in proposal.days] != expected_dates:
                raise AgentActionInputError(
                    "Route Agent must return every trip date in order, including rest days. "
                    f"Expected {[item.isoformat() for item in expected_dates]}, "
                    f"received {[item.date.isoformat() for item in proposal.days]}."
                )
            planned_ids = [item.place_id for day in proposal.days for item in day.stops]
            if len(planned_ids) != len(set(planned_ids)):
                raise AgentActionInputError("A place cannot appear more than once in the trip plan.")
            if not planned_ids:
                raise AgentActionInputError("At least one Discovery-selected Provider place is required.")
            _validate_route_place_ids(planned_ids, provider_places, discovery_selected_ids)
            required_topics = {
                topic for topic, topic_data in available_topics.items()
                if "required_place" in topic_data
            }
            if not required_topics.issubset(searched_topics):
                raise AgentActionInputError("Search every user-specified must-visit place before route planning.")
            if not required_topics.issubset(required_topics_found):
                raise AgentActionInputError("A user-specified must-visit place was not verified in Provider results.")
            if not required_place_ids.issubset(set(planned_ids)):
                missing_required_ids = sorted(required_place_ids - set(planned_ids))
                raise AgentActionInputError(
                    "Route Agent must include every confirmed must-visit internal Place ID. "
                    f"Missing IDs: {missing_required_ids}. Confirmed required IDs: {sorted(required_place_ids)}."
                )
            excluded_matches = [
                place_id for place_id in planned_ids
                if self._is_excluded(provider_places[place_id], request.excluded_types)
            ]
            if excluded_matches:
                raise AgentActionInputError("Route Agent included a place matching an explicitly excluded type.")

            stops, route_segments, daily_plan, is_mock = await self.route_agent.plan_multiday(
                proposal.days,
                travel_preference=request.travel_preference,
                pace=request.pace,
                request_id=context.request_id,
                correlation_id=context.correlation_id,
                task_id=context.task_id,
            )
            for day in daily_plan:
                for stop in day["stops"]:
                    place = provider_places[stop["place_id"]]
                    stop["required_by_user"] = stop["place_id"] in required_place_ids
                    stop["place_name"] = place.name
                    stop["place_category"] = place.category
            route_holder.update({
                "stops": stops,
                "route_segments": route_segments,
                "daily_plan": daily_plan,
                "is_mock": is_mock or any(place.source_type == "demo" for place in provider_places.values()),
                "travel_mode": {
                    "walking": "walking",
                    "public_transport": "transit",
                    "driving": "driving",
                    "mixed": "mixed",
                }[request.travel_preference],
            })
            return AgentLoopChildResult(
                summary=(
                    f"Route Agent arranged {len(stops)} selected real places across {len(daily_plan)} days. "
                    f"It measured {len(route_segments)} walking route legs through the registered Provider Tool."
                    if request.travel_preference == "walking"
                    else f"Route Agent arranged {len(stops)} real places across {len(daily_plan)} days. "
                         "The requested transport mode has no configured real route Provider, so no route estimates were created."
                ),
                result={
                    # Return the accepted Route Agent input shape. The persisted
                    # daily plan also contains route evidence that its input
                    # schema deliberately rejects during a later adjustment.
                    "days": [day.model_dump(mode="json") for day in proposal.days],
                    "route_evidence": [
                        {
                            "date": day["date"],
                            "route_support": day["route_support"],
                            "route_distance_m": day["route_distance_m"],
                            "route_duration_s": day["route_duration_s"],
                            "route_provider_names": day["route_provider_names"],
                            "is_mock": day["is_mock"],
                        }
                        for day in daily_plan
                    ],
                    "route_legs": self.route_agent.route_evidence_for_task(context.task_id),
                    "place_ids": planned_ids,
                    "provider_place_ids": [provider_places[place_id].provider_place_id for place_id in planned_ids],
                    "discovery_selected_place_ids": sorted(discovery_selected_ids),
                    "route_leg_count": len(route_segments),
                    "is_mock": route_holder["is_mock"],
                    "unsupported_transport": request.travel_preference != "walking",
                    "required_place_ids": sorted(required_place_ids),
                    "optional_place_ids": sorted(set(planned_ids) - required_place_ids),
                },
                provider_name="route_agent",
                is_mock=route_holder["is_mock"],
                loaded_skills=[{
                    "name": RouteAgent.name,
                    "version": self.route_agent.skill_version or "unknown",
                }],
            )

        task = AgentTask(
            task_id=task_id,
            request_id=request_id,
            correlation_id=correlation_id,
            instruction=(
                "Create an initial multi-day city trip from the user's structured requirements. "
                "First call discovery_agent with arguments shaped exactly as "
                "{\"topics\": [\"interest_0\"]}. The topics value must be an array containing one or two "
                "IDs copied exactly from available_search_topics in context. Do not send keywords or place names "
                "as Discovery Agent arguments. In the first Discovery action, include every available must_visit "
                "topic ID, up to the two-topic action limit, before optional interest topics. If there are more "
                "than two required topics, search all required topics in batches before optional interests. Batch "
                "currently useful approved topic IDs in one Discovery action instead of making one Discovery request "
                "per topic. Provider places and Discovery "
                "selections are separate sets. After results arrive, use the returned selected Place IDs and "
                "required_place_ids_found as progress evidence. Search another topic only when needed to find a "
                "missing user must-visit place, when no usable selected place remains, or when the structured "
                "requirements cannot otherwise be met. Daily stop limits are maximums, not targets. Do not spend "
                "another LLM call merely to fill every day or the daily cap with optional places. Once required "
                "places are Provider-backed and selected places can support a valid dated plan, choose route_agent. "
                "For route_agent, use only canonical internal place_id values listed inside selected_places in the "
                "latest Discovery result. Never pass a provider_place_id, and never "
                "schedule an ID that appears only under provider_places. Then call "
                "route_agent with arguments shaped as {\"days\": [...]}, "
                "containing an ordered plan for every trip date. "
                "Use only Place IDs and facts returned by search tools. Include must-visit places, exclude requested "
                "types, and follow the pace cap. When the user has not specified arrival windows, leave at least "
                "three hours between same-day suggested arrivals so measured walking and visits can fit. Finish only "
                "when the reviewed Route Agent result covers the trip. Preserve every required place. "
                "The result remains a candidate awaiting user confirmation."
            ),
            critic_guidance=(
                "Use planning_context as the authoritative structured source for the original travel_request, "
                "available_search_topics, pace, stop cap, dates, required places and exclusions. Do not infer or "
                "replace these constraints from the Super Agent's paraphrase. This Loop is incremental: accept a "
                "valid Discovery result as an intermediate step without requiring Route Agent output yet. Before "
                "accepting a final result, verify every scheduled ID is in selected_places and provider_places from "
                "Discovery evidence; user must-visit places are included; excluded types do not appear; every date "
                "is represented; daily stop counts match the pace cap; arrival times leave room for measured travel "
                "and visits; route distance and duration come only from route Tool records when travel_preference is walking. "
                "When travel_preference is public_transport, driving, or mixed and the route result explicitly says "
                "unsupported_transport, the absence of route legs and estimates is expected and must not trigger another "
                "Route Agent call. Preserve unknown hours as unknown and preserve all required user places."
            ),
            context={
                "travel_request": request.model_dump(mode="json"),
                "travel_preference": request.travel_preference,
                "available_search_topics": [
                    {"id": topic, **data} for topic, data in available_topics.items()
                ],
                "agent_argument_contracts": {
                    "discovery_agent": {
                        "required": ["topics"],
                        "additional_properties": False,
                        "topics": {
                            "type": "array",
                            "min_items": 1,
                            "max_items": 2,
                            "allowed_ids": list(available_topics),
                        },
                        "example": {"topics": list(available_topics)[:1]},
                    },
                    "route_agent": {
                        "required": ["days"],
                        "additional_properties": False,
                        "day_fields": ["date", "theme", "overview", "stops", "notes"],
                        "stop_fields": ["place_id", "arrival_time", "visit_duration_min", "notes"],
                        "example": {
                            "days": [{
                                "date": "YYYY-MM-DD",
                                "theme": "历史文化",
                                "overview": "仅使用 Discovery selected 的内部 Place ID。",
                                "stops": [{
                                    "place_id": "<selected_internal_place_id>",
                                    "arrival_time": "09:00",
                                    "visit_duration_min": 90,
                                    "notes": "建议参观",
                                }],
                                "notes": "必须为旅行日期范围内的每一天提供一项。",
                            }],
                        },
                    },
                },
                "daily_stop_cap": {"relaxed": 3, "moderate": 4, "packed": 5}[request.pace],
                "route_provider_support": (
                    "walking only"
                    if request.travel_preference == "walking"
                    else "no configured real route Provider for this transport mode; preserve route_support=unsupported_transport and do not invent distance, duration, or geometry"
                ),
            },
            allowed_agent_names={self.discovery_agent.name, RouteAgent.name},
            required_agent_names={self.discovery_agent.name, RouteAgent.name},
            allowed_tool_names=set(),
            required_tool_names=set(),
            required_tool_after_agent_names=set(),
            max_iterations=8,
            timeout_seconds=self.runtime.settings.super_agent_max_seconds,
            review_successful_actions_immediately=False,
            finish_after_approved_action=True,
        )
        record = await self.runtime.orchestrator.run(
            task,
            agents={
                self.discovery_agent.name: discover,
                RouteAgent.name: route,
            },
        )
        loop_state = record.loop_state
        if loop_state is None or loop_state.status != AgentLoopStatus.SUCCEEDED or "stops" not in route_holder:
            return ItineraryWorkflowResult(
                workflow={
                    "orchestrator": "super_agent_loop",
                    "status": "planning_failed",
                    "loop_status": loop_state.status.value if loop_state else "failed",
                    "terminal_reason": loop_state.terminal_reason.value if loop_state and loop_state.terminal_reason else "agent_failed",
                    "task_id": task_id,
                    "request_id": request_id,
                    "correlation_id": correlation_id,
                    "loop_trace": loop_state.trace_payload() if loop_state else None,
                    "agent_invocations": [item.model_dump(mode="json") for item in record.agent_invocations],
                    "tool_invocations": record.tool_invocations,
                    "critic_findings": loop_state.critic_findings if loop_state else [],
                    "is_mock": any(item.is_mock for item in loop_state.execution_results) if loop_state else False,
                },
                change=ItineraryChangeSummary(),
            )

        current, candidate = self.itinerary_service.create_ai_trip_candidate(
            owner_id=request.owner_id,
            city_id=request.destination_city_id,
            title=request.trip_title,
            stops=route_holder["stops"],
            route_segments=route_holder["route_segments"],
            travel_mode=route_holder["travel_mode"],
            planning_request=request.model_dump(mode="json"),
            daily_plan=route_holder["daily_plan"],
        )
        return ItineraryWorkflowResult(
            workflow={
                "orchestrator": "super_agent_loop",
                "route_agent": RouteAgent.name,
                "discovery_agent": self.discovery_agent.name,
                "critic": "workflow_critic_agent_and_deterministic_trip_checks",
                "task_id": task_id,
                "request_id": request_id,
                "correlation_id": correlation_id,
                "status": "awaiting_user_confirmation",
                "loop_status": loop_state.status.value,
                "terminal_reason": loop_state.terminal_reason.value if loop_state.terminal_reason else None,
                "loop_trace": loop_state.trace_payload(),
                "agent_invocations": [item.model_dump(mode="json") for item in record.agent_invocations],
                "tool_invocations": record.tool_invocations,
                "critic_findings": loop_state.critic_findings,
                "is_mock": route_holder["is_mock"],
                "unsupported_transport": request.travel_preference != "walking",
            },
            current=current,
            candidate=candidate,
            change=ItineraryChangeSummary(
                added_place_ids=[stop.place_id for stop in candidate.stops],
            ),
        )

    def _register_search_tool(self, provider) -> None:
        if self.registry.get("search_travel_places") is not None:
            return

        async def execute(arguments: TravelPlaceSearchInput, _context: ToolExecutionContext) -> NearbyPlacesResponse:
            return await provider.search_places(
                PlaceSearchRequest(
                    keywords=arguments.keywords,
                    city=arguments.city,
                    city_limit=True,
                    limit=arguments.limit,
                ),
                request_id=_context.request_id,
                correlation_id=_context.correlation_id,
            )

        self.registry.register(ToolDefinition(
            name="search_travel_places",
            description="Search bounded real Provider POIs in the user's destination city.",
            input_schema=TravelPlaceSearchInput,
            output_schema=NearbyPlacesResponse,
            required_permissions=frozenset({"places:search"}),
            execute=execute,
            timeout_seconds=15,
            origin="local",
            is_mock=bool(getattr(provider, "is_mock", False)),
        ))

    @staticmethod
    def _available_topics(request: TripPlanningRequest) -> dict[str, dict[str, str]]:
        topics: dict[str, dict[str, str]] = {}
        for index, interest in enumerate(request.interests):
            topics[f"interest_{index}"] = {"interest": interest}
        for index, required in enumerate(request.must_visit):
            topics[f"must_visit_{index}"] = {"required_place": required}
        return topics

    @staticmethod
    def _search_keywords(destination: str, topic: dict[str, str]) -> str:
        required = topic.get("required_place")
        if required:
            return required
        interest = topic["interest"]
        hint = next((value for key, value in TOPIC_HINTS.items() if key in interest.casefold()), interest)
        return f"{destination} {hint}"[:120]

    @staticmethod
    def _matches_required(place: PlaceRecord, required: str) -> bool:
        return AITripPlanningWorkflow._required_match_rank(place, required) is not None

    @staticmethod
    def _required_match_rank(place: PlaceRecord, required: str) -> int | None:
        """Match a must-visit request to a place name with deterministic disambiguation."""
        required_name = normalize_place_name(required)
        place_name = normalize_place_name(place.name)
        if not required_name or place_name == required_name:
            return 0 if place_name == required_name else None
        if not place_name.startswith(required_name):
            return None
        suffix = place_name[len(required_name):]
        accepted_suffixes = {
            normalize_place_name(value)
            for value in ("景区", "风景区", "风景名胜区", "国家公园", "国家森林公园", "自然保护区")
        }
        return 1 if suffix in accepted_suffixes else None

    @classmethod
    def _resolve_required_places(
        cls,
        topics: list[str],
        available_topics: dict[str, dict[str, str]],
        candidates_by_topic: dict[str, list[PlaceRecord]],
    ) -> tuple[set[str], set[str]]:
        """Return one deterministic Provider Place per required topic and unresolved topics."""
        resolved: set[str] = set()
        unresolved: set[str] = set()
        for topic in topics:
            required = available_topics.get(topic, {}).get("required_place")
            if not required:
                continue
            ranked = [
                (rank, place)
                for place in candidates_by_topic.get(topic, [])
                if (rank := cls._required_match_rank(place, required)) is not None
            ]
            if not ranked:
                unresolved.add(topic)
                continue
            best_rank = min(rank for rank, _place in ranked)
            best_places = {place.id: place for rank, place in ranked if rank == best_rank}
            if len(best_places) != 1:
                unresolved.add(topic)
                continue
            resolved.update(best_places)
        return resolved, unresolved

    @staticmethod
    def _include_required_selected_ids(
        selected_place_ids: list[str],
        required_place_ids: set[str],
    ) -> list[str]:
        """Keep model selections ordered while deterministically adding confirmed required IDs."""
        return selected_place_ids + [
            place_id for place_id in sorted(required_place_ids)
            if place_id not in selected_place_ids
        ]

    @staticmethod
    def _is_excluded(place: PlaceRecord, excluded_types: list[str]) -> bool:
        haystack = " ".join([place.category, place.subcategory or "", place.name]).casefold()
        return any(value.casefold() in haystack for value in excluded_types)

    @staticmethod
    def _place_evidence(place: PlaceRecord) -> dict[str, Any]:
        return {
            "place_id": place.id,
            "name": place.name,
            "address": place.address,
            "category": place.category,
            "subcategory": place.subcategory,
            "coordinates": place.coordinates.model_dump(mode="json") if place.coordinates else None,
            "provider_name": place.provider_name,
            "provider_place_id": place.provider_place_id,
            "source_name": place.source_name,
            "source_url": place.source_url,
            "verification_status": place.verification_status,
            "is_mock": place.source_type == "demo",
        }


def _validate_route_place_ids(
    place_ids: list[str],
    provider_places: dict[str, PlaceRecord],
    discovery_selected_ids: set[str],
) -> None:
    """Require canonical internal IDs with Provider evidence and explicit selection."""
    unknown_ids = set(place_ids) - set(provider_places)
    if unknown_ids:
        raise AgentActionInputError("Route Agent referenced an ID absent from internal Provider Place evidence.")
    unselected_ids = set(place_ids) - discovery_selected_ids
    if unselected_ids:
        raise AgentActionInputError(
            "Route Agent can use only canonical internal place_id values in Discovery selected_places."
        )
