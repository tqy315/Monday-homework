"""AI and manual itinerary edits using the shared Loop, Route Tool, and E1 versions."""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from city_quest.agents.discovery import DiscoveryAgent
from city_quest.agents.routes import RouteAgent, RouteCritic
from city_quest.agents.trip_planning import TravelPlaceSearchInput
from city_quest.agents.runtime import AgentExecutionContext
from city_quest.agents.schemas import AgentLoopChildResult, AgentLoopStatus, AgentTask
from city_quest.domain.catalog import PlaceSearchInput
from city_quest.domain.discovery import DiscoveryCandidate
from city_quest.domain.itinerary import (
    ItineraryChangeReason,
    ItineraryChangeSummary,
    ItineraryConflict,
    ItineraryInvariantError,
    ItinerarySnapshot,
    ItineraryWorkflowResult,
    SelectionSource,
    StopSpec,
    StopStatus,
    VersionProposal,
)
from city_quest.domain.itinerary_modification import ManualItineraryRevisionRequest
from city_quest.domain.trip_planning import PlannedDayInput, TripPlanningRequest
from city_quest.db.models.place import PlaceDiscovery
from city_quest.providers.contracts import NearbyPlacesResponse, PlaceSearchRequest
from city_quest.services.itineraries import ItineraryService
from city_quest.services.place_search import PlaceSearchService
from city_quest.services.places import PlaceService
from city_quest.tools.registry import ToolDefinition, ToolExecutionContext


class EditDiscoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keywords: str = Field(min_length=2, max_length=120)


class ItineraryRevisionWorkflow:
    """Prepare one user-confirmable candidate through the project runtime."""

    MAX_DISCOVERY_RESULTS = 10

    def __init__(self, session: Session, runtime) -> None:
        self.session = session
        self.runtime = runtime
        self.itineraries = ItineraryService(session)
        self.places = PlaceService(session)
        self.place_search = PlaceSearchService(session, runtime.places_provider)
        self.route_agent: RouteAgent = runtime.build_itinerary_workflow(session).route_agent
        self.discovery_agent = DiscoveryAgent(runtime.provider, runtime.skills)
        self.critic = RouteCritic()
        self._register_search_tool()

    def get_base(
        self,
        itinerary_id: str,
        *,
        expected_revision: int,
        base_version_number: int,
    ) -> tuple[ItinerarySnapshot, bool]:
        active = self.itineraries.get_current(itinerary_id)
        if active.state_revision != expected_revision:
            raise ItineraryConflict("The itinerary changed. Reload before submitting this edit.")
        history = self.itineraries.get_history(itinerary_id)
        candidate = next((item for item in history if item.status.value == "candidate"), None)
        if candidate:
            if candidate.version_number != base_version_number:
                raise ItineraryConflict("A candidate is awaiting confirmation. Select it as the edit base or resolve it first.")
            return candidate, True
        if active.version_number != base_version_number:
            raise ItineraryConflict("The requested edit base is not the current active version.")
        return active, False

    async def manual_revision(
        self,
        request: ManualItineraryRevisionRequest,
        *,
        itinerary_id: str,
        exploration_id: str | None,
        request_id: str,
        correlation_id: str,
    ) -> ItineraryWorkflowResult:
        base, replacing_candidate = self.get_base(
            itinerary_id,
            expected_revision=request.expected_revision,
            base_version_number=request.base_version_number,
        )
        self._validate_days(base, request.days)
        base_ids = {stop.place_id for stop in base.stops}
        requested_ids = {stop.place_id for day in request.days for stop in day.stops}
        removed_ids = base_ids - requested_ids
        added_ids = requested_ids - base_ids
        change_reason = (
            f"Manual edit by {request.actor_id}; added={','.join(sorted(added_ids)) or 'none'}; "
            f"removed={','.join(sorted(removed_ids)) or 'none'}; daily order or schedule may have changed."
        )
        return await self._create_candidate(
            base,
            request.days,
            actor_id=request.actor_id,
            expected_revision=request.expected_revision,
            replacing_candidate=replacing_candidate,
            created_by="manual_editor",
            change_reason=change_reason,
            request_id=request_id,
            correlation_id=correlation_id,
            user_removed_place_ids={stop.place_id for stop in base.stops}
            - {stop.place_id for day in request.days for stop in day.stops},
            exploration_id=exploration_id,
        )

    async def ai_revision(
        self,
        *,
        itinerary_id: str,
        actor_id: str,
        expected_revision: int,
        base_version_number: int,
        instruction: str,
        request_id: str,
        correlation_id: str,
    ) -> ItineraryWorkflowResult:
        base, replacing_candidate = self.get_base(
            itinerary_id,
            expected_revision=expected_revision,
            base_version_number=base_version_number,
        )
        original_days = self._base_days(base)
        task_id = str(uuid4())
        city_id = self._city_id(base)
        city_ids = {city_id}
        if city_id == "changsha":
            city_ids.add("长沙")
        place_records = {
            item.id: item
            for candidate_city in city_ids
            for item in self.places.list_city(candidate_city)
        }
        allowed_place_ids = set(place_records)
        selected_place_ids: set[str] = set()
        planned: dict[str, Any] = {}
        planning_request = self._planning_request(base, original_days, actor_id)

        async def discover(arguments: dict[str, Any], context: AgentExecutionContext) -> AgentLoopChildResult:
            keywords = EditDiscoveryInput.model_validate(arguments).keywords
            result = await self.runtime.registry.execute(
                "search_travel_places",
                {
                    "keywords": keywords,
                    "city": str((base.planning_request or {}).get("destination") or self._city_id(base)),
                    "limit": self.MAX_DISCOVERY_RESULTS,
                },
                ToolExecutionContext(
                    task_id=context.task_id,
                    request_id=context.request_id,
                    correlation_id=context.correlation_id,
                    actor="super_agent",
                    permissions={"places:search"},
                ),
            )
            provider_result: NearbyPlacesResponse = result.output  # type: ignore[assignment]
            provider_places = [
                item for item in provider_result.places[:self.MAX_DISCOVERY_RESULTS]
                if item.coordinates is not None and self._eligible_provider_attraction(item)
            ]
            eligible_ids = {item.provider_place_id for item in provider_places if item.provider_place_id}
            normalized = self.place_search.persist_results(
                PlaceSearchInput(
                    keywords=keywords,
                    city_id=self._city_id(base),
                    city_name=str((base.planning_request or {}).get("destination") or self._city_id(base)),
                    limit=self.MAX_DISCOVERY_RESULTS,
                ),
                provider_result,
            )
            eligible = [
                item for item in normalized.places
                if item.place.coordinates is not None
                and (not item.place.provider_place_id or item.place.provider_place_id in eligible_ids)
                and item.place.category.value in {
                    "landmark", "historic_site", "museum", "park", "public_space", "cultural_site",
                }
            ]
            candidates = [DiscoveryCandidate(
                place_id=item.place.id,
                provider_place_id=item.place.provider_place_id,
                name=item.place.name,
                coordinates=item.place.coordinates,
                source_name=item.place.source_name,
                is_mock=item.is_mock,
            ) for item in eligible]
            execution = await self.discovery_agent.analyze(
                candidates,
                context,
                instruction=(
                    f"Choose only appropriate attraction or cultural-place IDs from these Provider results for this request: {instruction}. "
                    "Do not select transport facilities, parking, or other infrastructure. Do not invent facts or IDs."
                ),
            )
            chosen = set(execution.output.selected_place_ids)
            if not chosen:
                raise ValueError("Discovery Agent found no suitable Provider-backed place for the requested addition.")
            selected_place_ids.update(chosen)
            for item in eligible:
                if item.place.id in chosen:
                    place_records[item.place.id] = item.place
                    allowed_place_ids.add(item.place.id)
            output = execution.output
            return AgentLoopChildResult(
                summary=f"Discovery Agent selected {len(chosen)} eligible places from {len(eligible)} real Provider results.",
                result={
                    "keywords": keywords,
                    "provider_name": provider_result.provider_name,
                    "places": [
                        {"place_id": item.place.id, "name": item.place.name, "category": item.place.category.value,
                         "address": item.place.address, "provider_place_id": item.place.provider_place_id,
                         "source_name": item.place.source_name, "is_mock": item.is_mock}
                        for item in eligible if item.place.id in chosen
                    ],
                    "selected_place_ids": sorted(chosen),
                    "is_mock": provider_result.is_mock,
                },
                provider_name=execution.provider_name,
                model_name=execution.model_name,
                duration_ms=execution.duration_ms,
                attempts=execution.attempts,
                is_mock=execution.is_mock or provider_result.is_mock,
                loaded_skills=[{"name": item.metadata.name, "version": item.metadata.version} for item in execution.skills],
            )

        async def route(arguments: dict[str, Any], context: AgentExecutionContext) -> AgentLoopChildResult:
            days = [PlannedDayInput.model_validate(item) for item in arguments.get("days", [])]
            self._validate_days(base, days)
            day_place_ids = [stop.place_id for day in days for stop in day.stops]
            if not day_place_ids or len(day_place_ids) != len(set(day_place_ids)):
                raise ValueError("A revision must contain distinct itinerary stops.")
            if not set(day_place_ids).issubset(allowed_place_ids):
                raise ValueError("Route Agent can use only current itinerary Places or IDs selected by Discovery Agent.")
            new_ids = set(day_place_ids) - {stop.place_id for stop in base.stops}
            if not new_ids.issubset(selected_place_ids):
                raise ValueError("Every added Place must be returned and selected by Discovery Agent.")
            removed_ids = {stop.place_id for stop in base.stops} - set(day_place_ids)
            explicitly_removed = set(arguments.get("user_removed_place_ids", []))
            intent = task.context.get("revision_intent", {})
            declared_targets = set(intent.get("target_place_ids", []))
            if removed_ids - explicitly_removed:
                raise ValueError("Route Agent cannot silently remove a user-selected Place. Identify the removals requested by the user.")
            if explicitly_removed - declared_targets:
                raise ValueError("The proposed removal does not match the structured user revision intent.")
            for place_id in new_ids:
                self.itineraries.record_user_selection(base.itinerary_id, place_id, actor_id=actor_id)
            plan = await self.route_agent.plan_multiday(
                days,
                travel_preference=self._travel_preference(base),
                pace=(base.planning_request or {}).get("pace", "moderate"),
                request_id=context.request_id,
                correlation_id=context.correlation_id,
                task_id=context.task_id,
            )
            stops, route_segments, daily_plan, is_mock = plan
            stops = self._preserve_stop_state(base, stops, place_records)
            proposal = self._proposal(
                base,
                stops=stops,
                route_segments=route_segments,
                daily_plan=daily_plan,
                planning_request=planning_request.model_dump(mode="json"),
                expected_revision=expected_revision,
                created_by="super_agent",
                change_reason=f"AI revision requested by {actor_id}: {instruction}",
                source_version_number=base_version_number,
                user_removed_place_ids=removed_ids,
                actor_id=actor_id,
            )
            self.itineraries.validate_proposal(proposal)
            expected_pairs = self._daily_pairs(daily_plan)
            findings = self.critic.review(
                self._planned_itinerary(stops, route_segments, is_mock),
                expected_leg_count=len(expected_pairs),
                expected_pairs=expected_pairs,
            )
            if findings:
                raise ItineraryInvariantError("Route Critic rejected revision: " + " ".join(findings))
            planned.update({
                "proposal": proposal,
                "days": days,
                "stops": stops,
                "route_segments": route_segments,
                "daily_plan": daily_plan,
                "is_mock": is_mock,
                "removed_ids": sorted(removed_ids),
            })
            return AgentLoopChildResult(
                summary=f"Route Agent prepared {len(stops)} stops and {len(route_segments)} Provider-backed route legs.",
                result={
                    "days": [item.model_dump(mode="json") for item in days],
                    "place_ids": day_place_ids,
                    "added_place_ids": sorted(new_ids),
                    "removed_place_ids": sorted(removed_ids),
                    "required_place_ids": [stop.place_id for stop in stops if stop.original_user_selection],
                    "route_leg_count": len(route_segments),
                    "route_pairs": expected_pairs,
                    "is_mock": is_mock,
                    "critic_findings": [],
                },
                provider_name="route_agent",
                is_mock=is_mock,
            )

        task = AgentTask(
            task_id=task_id,
            request_id=request_id,
            correlation_id=correlation_id,
            instruction=(
                "Revise the selected existing itinerary based on the user's natural-language instruction. "
                "On the first decision, return revision_intent with the requested operation and any known date/place IDs, "
                "search keywords, order constraints, preserved places, and clarification needs. "
                "Use only the current version and Provider-backed search results. Call Discovery Agent only when adding a new place. "
                "Call Route Agent with a complete dated plan whenever stop/day/order structure changes. "
                "Review Critic findings before finishing. Do not remove a user-selected place unless it is clearly named "
                "in the user's request and listed in user_removed_place_ids. Never invent places, routes, or coordinates. "
                "Finish only with a complete plan."
            ),
            critic_guidance=(
                "Check that the requested change is reflected in the final dated plan; every non-current added place came "
                "from Discovery Agent evidence; protected stops remain; only explicit requested removals occur; no duplicate "
                "Place IDs exist and measured route legs cover each same-day adjacent pair. Reject unsupported place or route claims."
            ),
            context={
                "user_request": instruction,
                "itinerary_id": itinerary_id,
                "base_version_number": base.version_number,
                "source_version_status": base.status.value,
                "expected_revision": expected_revision,
                "active_version_number": self.itineraries.get_current(itinerary_id).version_number,
                "daily_plan": original_days,
                "stops": [
                    {"place_id": stop.place_id, "name": place_records[stop.place_id].name if stop.place_id in place_records else stop.place_id,
                     "status": stop.status.value, "is_locked": stop.is_locked,
                     "original_user_selection": stop.original_user_selection,
                     "date": self._stop_date(base, stop.place_id)}
                    for stop in base.stops
                ],
                "planning_request": base.planning_request,
                "available_existing_place_ids": sorted(allowed_place_ids),
                "protected_place_ids": [stop.place_id for stop in base.stops if stop.status != StopStatus.PLANNED or stop.is_locked],
                "must_preserve_place_ids": [stop.place_id for stop in base.stops if stop.original_user_selection],
            },
            allowed_agent_names={"discovery_agent", RouteAgent.name},
            required_agent_names={RouteAgent.name},
            allowed_tool_names=set(),
            required_tool_names=set(),
            required_tool_after_agent_names=set(),
            requires_revision_intent=True,
            max_iterations=8,
            timeout_seconds=self.runtime.settings.super_agent_max_seconds,
        )
        record = await self.runtime.orchestrator.run(
            task,
            agents={"discovery_agent": discover, RouteAgent.name: route},
        )
        loop = record.loop_state
        intent = loop.current_context.get("revision_intent") if loop else None
        if intent and intent.get("clarification_required"):
            return ItineraryWorkflowResult(
                workflow=self._workflow_payload(record, task_id, request_id, correlation_id, status="clarification_required")
                | {"clarification_questions": intent.get("clarification_questions", [])},
                current=self.itineraries.get_current(itinerary_id),
                candidate=None,
                change=ItineraryChangeSummary(),
            )
        if loop is None or loop.status != AgentLoopStatus.SUCCEEDED or "proposal" not in planned:
            return ItineraryWorkflowResult(
                workflow=self._workflow_payload(record, task_id, request_id, correlation_id, status="revision_failed"),
                current=self.itineraries.get_current(itinerary_id),
                candidate=None,
                change=ItineraryChangeSummary(),
            )
        final_proposal = planned["proposal"].model_copy(update={
            "planning_request": planning_request.model_dump(mode="json"),
        })
        candidate = self.itineraries.propose(final_proposal)
        active = self.itineraries.get_current(itinerary_id)
        return ItineraryWorkflowResult(
            workflow=self._workflow_payload(record, task_id, request_id, correlation_id, status="awaiting_user_confirmation")
            | {
                "revision_intent": intent,
                "is_mock": (
                    planned["is_mock"]
                    or any(item.is_mock for item in record.loop_state.execution_results)
                    or any(item.is_mock for item in record.agent_invocations)
                ),
                "change_reason": instruction,
            },
            current=active,
            candidate=candidate,
            change=self._compare(base, candidate),
        )

    async def _create_candidate(
        self,
        base: ItinerarySnapshot,
        days: list[PlannedDayInput],
        *,
        actor_id: str,
        expected_revision: int,
        replacing_candidate: bool,
        created_by: str,
        change_reason: str,
        request_id: str,
        correlation_id: str,
        user_removed_place_ids: set[str],
        exploration_id: str | None = None,
    ) -> ItineraryWorkflowResult:
        self._validate_days(base, days)
        base_ids = {stop.place_id for stop in base.stops}
        requested_ids = {stop.place_id for day in days for stop in day.stops}
        added_ids = requested_ids - base_ids
        city_id = self._city_id(base)
        city_ids = {city_id}
        if city_id == "changsha":
            city_ids.add("长沙")
        place_records = {
            item.id: item
            for candidate_city in city_ids
            for item in self.places.list_city(candidate_city)
        }
        if not requested_ids.issubset(place_records):
            raise ItineraryInvariantError("Every manually added stop must be an existing city Place from search or discovery.")
        for place_id in added_ids:
            discovery = self.session.scalar(select(PlaceDiscovery).where(
                PlaceDiscovery.exploration_id == exploration_id,
                PlaceDiscovery.place_id == place_id,
            )) if exploration_id else None
            if discovery is not None:
                self.itineraries.select_discovered_place(exploration_id, place_id)
            self.itineraries.record_user_selection(
                itinerary_id=base.itinerary_id,
                place_id=place_id,
                actor_id=actor_id,
                exploration_id=exploration_id if discovery is not None else None,
            )
        plan = await self.route_agent.plan_multiday(
            days,
            travel_preference=self._travel_preference(base),
            pace=(base.planning_request or {}).get("pace", "moderate"),
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=str(uuid4()),
        )
        stops, route_segments, daily_plan, is_mock = plan
        stops = self._preserve_stop_state(base, stops, place_records)
        request = self._planning_request(base, days, actor_id)
        proposal = self._proposal(
            base,
            stops=stops,
            route_segments=route_segments,
            daily_plan=daily_plan,
            planning_request=request.model_dump(mode="json"),
            expected_revision=expected_revision,
            created_by=created_by,
            change_reason=change_reason,
            source_version_number=base.version_number,
            user_removed_place_ids=user_removed_place_ids,
            actor_id=actor_id,
        )
        self.itineraries.validate_proposal(proposal)
        pairs = self._daily_pairs(daily_plan)
        findings = self.critic.review(
            self._planned_itinerary(stops, route_segments, is_mock),
            expected_leg_count=len(pairs),
            expected_pairs=pairs,
        )
        if findings:
            raise ItineraryInvariantError("Route Critic rejected manual edit: " + " ".join(findings))
        candidate = self.itineraries.propose(proposal)
        return ItineraryWorkflowResult(
            workflow={
                "orchestrator": "manual_itinerary_editor",
                "status": "awaiting_user_confirmation",
                "base_version_number": base.version_number,
                "replacing_candidate": replacing_candidate,
                "loop_trace": None,
                "critic": "deterministic_route_critic_and_itinerary_service",
                "route_provider_is_mock": is_mock,
                "change_reason": change_reason,
                "tool_invocations": [
                    item.model_dump(mode="json") for item in self.runtime.registry.execution_records
                    if item.correlation_id == correlation_id
                    and item.name == RouteAgent.tool_name
                ],
            },
            current=self.itineraries.get_current(base.itinerary_id),
            candidate=candidate,
            change=self._compare(base, candidate),
        )

    def _register_search_tool(self) -> None:
        if self.runtime.registry.get("search_travel_places") is not None:
            return

        async def execute(arguments: TravelPlaceSearchInput, context: ToolExecutionContext) -> NearbyPlacesResponse:
            return await self.runtime.places_provider.search_places(
                PlaceSearchRequest(
                    keywords=arguments.keywords, city=arguments.city, city_limit=True, limit=arguments.limit,
                ),
                request_id=context.request_id,
                correlation_id=context.correlation_id,
            )

        self.runtime.registry.register(ToolDefinition(
            name="search_travel_places",
            description="Search real Provider POIs in the itinerary destination city.",
            input_schema=TravelPlaceSearchInput,
            output_schema=NearbyPlacesResponse,
            required_permissions=frozenset({"places:search"}),
            execute=execute,
            timeout_seconds=15,
            origin="local",
            is_mock=bool(getattr(self.runtime.places_provider, "is_mock", False)),
        ))

    def _planning_request(
        self,
        base: ItinerarySnapshot,
        days: list[PlannedDayInput],
        actor_id: str,
    ) -> TripPlanningRequest:
        raw = dict(base.planning_request or {})
        if not raw:
            city_id = self._city_id(base)
            raw = {
                "owner_id": actor_id,
                "destination": city_id,
                "destination_city_id": city_id,
                "start_date": days[0].date.isoformat(),
                "end_date": days[-1].date.isoformat(),
                "travelers": 1,
                "interests": ["itinerary revision"],
                "pace": "moderate",
                "travel_preference": self._travel_preference(base),
                "must_visit": [],
                "excluded_types": [],
                "special_requirements": "",
            }
        for legacy_key in (
            "budget_amount", "currency", "budget_level", "budget_scope", "include_tickets",
            "include_food", "include_transport", "include_intercity_transport", "include_accommodation",
            "include_activities", "include_shopping", "user_provided_costs",
        ):
            raw.pop(legacy_key, None)
        request = TripPlanningRequest.model_validate(raw)
        expected_dates = [request.start_date + timedelta(days=index) for index in range(request.day_count)]
        if [item.date for item in days] != expected_dates:
            raise ItineraryInvariantError("An itinerary edit must include every original travel date in order.")
        return request

    def _validate_days(self, base: ItinerarySnapshot, days: list[PlannedDayInput]) -> None:
        if not days or [item.date for item in days] != sorted(set(item.date for item in days)):
            raise ItineraryInvariantError("Dated itinerary days must be unique and ordered.")
        if len({stop.place_id for day in days for stop in day.stops}) != sum(len(day.stops) for day in days):
            raise ItineraryInvariantError("A Place cannot appear twice or on multiple dates.")
        self._planning_request(base, days, "itinerary-editor")

    def _preserve_stop_state(self, base, planned_stops, place_records):
        previous = {item.place_id: item for item in base.stops}
        result = []
        for item in planned_stops:
            existing = previous.get(item.place_id)
            if existing:
                result.append(item.model_copy(update={
                    "status": existing.status,
                    "is_locked": existing.is_locked,
                    "original_user_selection": existing.original_user_selection,
                    "selection_source": existing.selection_source,
                    "added_by": existing.added_by,
                    "completed_at": existing.completed_at,
                }))
            else:
                result.append(item.model_copy(update={
                    "selection_source": SelectionSource.USER,
                    "added_by": "user",
                    "original_user_selection": False,
                }))
        return result

    def _proposal(self, base, *, stops, route_segments, daily_plan, planning_request,
                  expected_revision, created_by, change_reason, source_version_number, user_removed_place_ids, actor_id):
        return VersionProposal(
            itinerary_id=base.itinerary_id,
            expected_revision=expected_revision,
            stops=stops,
            route_segments=route_segments,
            created_by=created_by,
            change_reason=change_reason[:1_000],
            travel_mode=base.travel_mode,
            time_budget_min=base.time_budget_min,
            start_location=base.start_location,
            created_reason=ItineraryChangeReason.MANUAL_REORDER,
            planning_request=planning_request,
            daily_plan=daily_plan,
            source_version_number=source_version_number,
            user_removed_place_ids=sorted(user_removed_place_ids),
            actor_id=actor_id,
        )

    @staticmethod
    def _eligible_provider_attraction(place) -> bool:
        evidence = " ".join((place.name, place.category or "", place.typecode or "")).casefold()
        infrastructure_terms = (
            "停车", "停车场", "停车位", "地铁站", "公交站", "汽车站", "火车站", "高铁站",
            "机场", "客运", "交通枢纽", "加油站", "服务区", "收费站", "parking", "bus stop",
            "railway station", "subway station", "metro station", "airport", "gas station",
        )
        return not any(term in evidence for term in infrastructure_terms)

    @staticmethod
    def _daily_pairs(daily_plan):
        return [
            (left["place_id"], right["place_id"])
            for day in daily_plan
            for left, right in zip(day.get("stops", []), day.get("stops", [])[1:])
        ]

    @staticmethod
    def _planned_itinerary(stops, route_segments, is_mock):
        from city_quest.services.route_planning import PlannedItinerary
        return PlannedItinerary(
            stops=stops,
            route_segments=route_segments,
            total_distance_m=sum(item.distance_m for item in route_segments),
            total_duration_s=sum(item.duration_s for item in route_segments),
            is_mock=is_mock,
        )

    @staticmethod
    def _base_days(base: ItinerarySnapshot) -> list[PlannedDayInput]:
        if base.daily_plan:
            return [PlannedDayInput.model_validate({
                key: day[key] for key in ("date", "theme", "overview", "stops", "notes") if key in day
            }) for day in base.daily_plan]
        day_date = date.today()
        return [PlannedDayInput(
            date=day_date,
            theme="行程调整",
            overview="根据当前行程重新安排。",
            stops=[{
                "place_id": stop.place_id,
                "arrival_time": stop.arrival_time_estimate.time().isoformat(timespec="minutes") if stop.arrival_time_estimate else time(9 + index * 2, 0).isoformat(timespec="minutes"),
                "visit_duration_min": int(stop.visit_duration_estimate_min or 60),
                "notes": "建议安排",
            } for index, stop in enumerate(base.stops)],
        )]

    @staticmethod
    def _stop_date(base, place_id):
        for day in base.daily_plan:
            if any(stop.get("place_id") == place_id for stop in day.get("stops", [])):
                return day.get("date")
        return None

    @staticmethod
    def _city_id(base):
        if base.planning_request:
            value = str(base.planning_request.get("destination_city_id") or base.planning_request.get("destination") or "changsha").strip().casefold()
            return "changsha" if value in {"长沙", "changsha"} else value
        return "changsha"

    @staticmethod
    def _travel_preference(base):
        if base.planning_request:
            return base.planning_request.get("travel_preference", "walking")
        return "walking" if base.travel_mode == "walking" else base.travel_mode

    @staticmethod
    def _compare(before: ItinerarySnapshot, after: ItinerarySnapshot) -> ItineraryChangeSummary:
        old_ids = [item.place_id for item in before.stops]
        new_ids = [item.place_id for item in after.stops]
        old_distance = sum(item.distance_m or 0 for item in before.route_segments) if before.route_segments else None
        new_distance = sum(item.distance_m or 0 for item in after.route_segments) if after.route_segments else None
        old_duration = sum(item.duration_s or 0 for item in before.route_segments) if before.route_segments else None
        new_duration = sum(item.duration_s or 0 for item in after.route_segments) if after.route_segments else None
        old_days = {day.get("date"): [item.get("place_id") for item in day.get("stops", [])] for day in before.daily_plan}
        new_days = {day.get("date"): [item.get("place_id") for item in day.get("stops", [])] for day in after.daily_plan}
        return ItineraryChangeSummary(
            added_place_ids=[item for item in new_ids if item not in old_ids],
            removed_place_ids=[item for item in old_ids if item not in new_ids],
            moved_place_ids=[item for item in old_ids if item in new_ids and (
                old_ids.index(item) != new_ids.index(item)
                or next((day for day, ids in old_days.items() if item in ids), None)
                != next((day for day, ids in new_days.items() if item in ids), None)
            )],
            old_distance_m=old_distance, new_distance_m=new_distance,
            distance_delta_m=new_distance - old_distance if new_distance is not None and old_distance is not None else None,
            old_duration_s=old_duration, new_duration_s=new_duration,
            duration_delta_s=new_duration - old_duration if new_duration is not None and old_duration is not None else None,
            changed_day_dates=sorted(day for day in set(old_days) | set(new_days) if old_days.get(day) != new_days.get(day) and day),
        )

    @staticmethod
    def _workflow_payload(record, task_id, request_id, correlation_id, *, status):
        loop = record.loop_state
        return {
            "orchestrator": "super_agent_loop",
            "task_id": task_id,
            "request_id": request_id,
            "correlation_id": correlation_id,
            "status": status,
            "loop_status": loop.status.value if loop else "failed",
            "terminal_reason": loop.terminal_reason.value if loop and loop.terminal_reason else None,
            "loop_trace": loop.trace_payload() if loop else None,
            "agent_invocations": [item.model_dump(mode="json") for item in record.agent_invocations],
            "tool_invocations": record.tool_invocations,
            "critic_findings": loop.critic_findings if loop else [],
        }
