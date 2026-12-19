"""Route Agent, deterministic Critic, and Super Agent itinerary workflow."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from city_quest.db.models.exploration import ExplorationSession

from city_quest.agents.schemas import AgentLoopChildResult, AgentLoopStatus, AgentTask
from city_quest.domain.trip_planning import PlannedDayInput
from city_quest.domain.itinerary import (
    InitialItineraryInput,
    ItineraryChangeReason,
    ItineraryChangeSummary,
    ItineraryConflict,
    ItineraryInvariantError,
    ItinerarySnapshot,
    ItineraryWorkflowResult,
    SelectionSource,
    RouteSegmentSpec,
    StopSpec,
    VersionProposal,
)
from city_quest.providers.contracts import Coordinates, RouteRequest, RouteResponse
from city_quest.providers.routing.base import RoutingProvider
from city_quest.services.itineraries import ItineraryService
from city_quest.services.exploration_catalog import ExplorationCatalogService
from city_quest.services.route_planning import PlannedItinerary, RoutePlanningService
from city_quest.skills.loader import SkillsLoader
from city_quest.tools.registry import ToolDefinition, ToolExecutionContext, ToolRegistry


class WalkingRouteToolInput(BaseModel):
    """Provider request parameters exposed through the Tool Registry."""

    model_config = ConfigDict(extra="forbid")

    request: RouteRequest
    request_id: str | None = None
    correlation_id: str | None = None


class WalkingRouteToolOutput(BaseModel):
    """Validated route data and provenance returned by the routing tool."""

    route: RouteResponse


class RouteAgent:
    """Use the registered routing tool and deterministic insertion service."""

    name = "route_agent"
    tool_name = "calculate_walking_route"

    def __init__(
        self,
        session: Session,
        provider: RoutingProvider,
        registry: ToolRegistry,
        skill_loader: SkillsLoader,
    ) -> None:
        self.registry = registry
        self.skill_loader = skill_loader
        self.skill_version: str | None = None
        self._last_route_invocation_by_task: dict[str, str] = {}
        self._route_evidence_by_task: dict[str, list[dict[str, Any]]] = {}
        if self.registry.get(self.tool_name) is None:
            self.registry.register(ToolDefinition(
                name=self.tool_name,
                description="Calculate a provider-measured walking route with real distance, duration, and geometry.",
                input_schema=WalkingRouteToolInput,
                output_schema=WalkingRouteToolOutput,
                required_permissions=frozenset({"routing:walking"}),
                execute=self._build_tool(provider),
                timeout_seconds=20,
                origin="local",
                is_mock=bool(getattr(provider, "is_mock", False)),
            ))
        self.planner = RoutePlanningService(
            session,
            provider,
            calculate_route=self._calculate_through_registry,
        )

    async def plan_initial(
        self,
        request: InitialItineraryInput,
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> PlannedItinerary:
        self._load_skill()
        return await self.planner.plan_initial(
            request.selected_place_ids,
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=task_id,
        )

    async def plan_addition(
        self,
        itinerary_id: str,
        place_id: str,
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> PlannedItinerary:
        self._load_skill()
        planned = await self.planner.plan_addition(
            itinerary_id, place_id,
            request_id=request_id, correlation_id=correlation_id, task_id=task_id,
        )
        records = [
            item for item in self.registry.execution_records
            if item.task_id == task_id and item.name == self.tool_name and item.status == "succeeded"
        ]
        reused_pairs = self.planner.reused_route_pairs_for_task(task_id)
        record_index = 0
        evidence = []
        for index, leg in enumerate(planned.route_segments):
            pair = (leg.from_place_id, leg.to_place_id)
            retained = pair in reused_pairs
            invocation_id = None
            if not retained and record_index < len(records):
                invocation_id = records[record_index].invocation_id
                record_index += 1
            evidence.append({
                "from_place_id": leg.from_place_id,
                "to_place_id": leg.to_place_id,
                "tool_name": self.tool_name,
                "tool_invocation_id": invocation_id,
                "route_call_sequence": index + 1,
                "status": "retained" if retained else "succeeded",
                "provider_name": leg.provider_name,
                "distance_m": leg.distance_m,
                "duration_s": leg.duration_s,
                "geometry_points": len(leg.geometry),
                "is_mock": leg.is_mock,
            })
        self._route_evidence_by_task[task_id] = evidence
        return planned

    async def plan_remaining(
        self,
        current: ItinerarySnapshot,
        anchor_place_id: str,
        *,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> PlannedItinerary:
        self._load_skill()
        return await self.planner.plan_remaining(
            current, anchor_place_id,
            request_id=request_id, correlation_id=correlation_id, task_id=task_id,
        )

    async def plan_multiday(
        self,
        days: list[PlannedDayInput],
        *,
        travel_preference: str,
        pace: str,
        auto_schedule: bool = False,
        protected_place_ids: set[str] | None = None,
        preserved_route_segments: list[Any] | None = None,
        request_id: str,
        correlation_id: str,
        task_id: str,
    ) -> tuple[list[Any], list[Any], list[dict[str, Any]], bool]:
        """Validate daily order and measure only supported within-day walking legs.

        Manual itinerary edits may ask the route agent to assign feasible arrival
        times. In that mode each day starts at 09:00 and each following stop is
        moved forward when measured walking time requires it.
        Agent generated plans keep strict validation and still fail on conflicts.
        """
        self._load_skill()
        all_specs = []
        route_segments = []
        daily_plan: list[dict[str, Any]] = []
        route_evidence: list[dict[str, Any]] = []
        protected_ids = protected_place_ids or set()
        preserved_by_pair = {
            (segment.from_place_id, segment.to_place_id): segment
            for segment in (preserved_route_segments or [])
        }
        all_place_ids = [stop.place_id for day in days for stop in day.stops]
        if not all_place_ids or len(all_place_ids) != len(set(all_place_ids)):
            raise ItineraryInvariantError("A multi-day plan must contain distinct provider-backed places")
        places = self.planner._places(all_place_ids)
        max_stops_per_day = {"relaxed": 3, "moderate": 4, "packed": 5}[pace]
        if any(len(day.stops) > max_stops_per_day for day in days):
            raise ItineraryInvariantError(
                f"The {pace} pace allows at most {max_stops_per_day} places per day."
            )

        use_walking_routes = travel_preference == "walking"
        is_mock = False
        for day in days:
            day_specs = []
            day_segments = []
            scheduled_arrivals: list[str] = []
            previous_arrival: datetime | None = None
            previous_visit_min = 0
            for item in day.stops:
                arrival = datetime.combine(
                    day.date,
                    time(9, 0) if auto_schedule and not day_specs
                    else time.fromisoformat(item.arrival_time),
                )
                if previous_arrival is not None:
                    if use_walking_routes:
                        origin = places[day_specs[-1].place_id]
                        destination = places[item.place_id]
                        pair = (day_specs[-1].place_id, item.place_id)
                        preserved = preserved_by_pair.get(pair)
                        can_reuse = (
                            preserved is not None
                            and pair[0] in protected_ids
                            and pair[1] in protected_ids
                            and preserved.distance_m is not None
                            and preserved.duration_s is not None
                            and preserved.geometry is not None
                            and len(preserved.geometry) >= 2
                            and preserved.coordinate_system
                            and preserved.provider_name
                        )
                        if can_reuse:
                            leg = RouteSegmentSpec(
                                from_place_id=pair[0],
                                to_place_id=pair[1],
                                travel_mode="walking",
                                distance_m=preserved.distance_m,
                                duration_s=preserved.duration_s,
                                geometry=preserved.geometry,
                                coordinate_system=preserved.coordinate_system,
                                provider_name=preserved.provider_name,
                                is_mock=preserved.is_mock,
                            )
                            invocation_id = None
                            evidence_status = "retained"
                        else:
                            response = await self.planner.calculate_route(
                                RouteRequest(
                                    origin=Coordinates(
                                        longitude=origin.longitude,
                                        latitude=origin.latitude,
                                        coordinate_system=origin.coordinate_system,
                                    ),
                                    destination=Coordinates(
                                        longitude=destination.longitude,
                                        latitude=destination.latitude,
                                        coordinate_system=destination.coordinate_system,
                                    ),
                                    travel_mode="walking",
                                ),
                                request_id=request_id,
                                correlation_id=correlation_id,
                                task_id=task_id,
                            )
                            leg = self.planner._route_spec(pair[0], pair[1], response)
                            invocation_id = self._last_route_invocation_by_task.get(task_id)
                            evidence_status = "succeeded"
                        route_evidence.append({
                            "date": day.date.isoformat(),
                            "from_place_id": pair[0],
                            "to_place_id": pair[1],
                            "tool_name": self.tool_name,
                            "tool_invocation_id": invocation_id,
                            "route_call_sequence": len(route_evidence) + 1,
                            "status": evidence_status,
                            "provider_name": leg.provider_name,
                            "distance_m": leg.distance_m,
                            "duration_s": leg.duration_s,
                            "geometry_points": len(leg.geometry),
                            "is_mock": leg.is_mock,
                        })
                        day_segments.append(leg)
                        route_segments.append(leg)
                        is_mock = is_mock or leg.is_mock
                        earliest_next = previous_arrival + timedelta(
                            minutes=previous_visit_min + leg.duration_s / 60,
                        )
                        if arrival < earliest_next:
                            if not auto_schedule:
                                raise ItineraryInvariantError(
                                    f"The schedule on {day.date.isoformat()} conflicts with measured walking time."
                                )
                            scheduled = earliest_next.replace(second=0, microsecond=0)
                            if scheduled < earliest_next:
                                scheduled += timedelta(minutes=1)
                            arrival = scheduled
                        route_distance = leg.distance_m
                        route_duration_min = leg.duration_s / 60
                    else:
                        route_distance = None
                        route_duration_min = None
                        if auto_schedule:
                            earliest_next = previous_arrival + timedelta(
                                minutes=previous_visit_min + 90,
                            )
                            if arrival < earliest_next:
                                arrival = earliest_next
                else:
                    route_distance = None
                    route_duration_min = None
                spec = StopSpec(
                    place_id=item.place_id,
                    selection_source=SelectionSource.AGENT,
                    added_by="agent",
                    arrival_time_estimate=arrival,
                    visit_duration_estimate_min=item.visit_duration_min,
                    route_distance_from_previous_m=route_distance,
                    route_duration_from_previous_min=route_duration_min,
                )
                day_specs.append(spec)
                all_specs.append(spec)
                scheduled_arrivals.append(arrival.time().isoformat(timespec="minutes"))
                previous_arrival = arrival
                previous_visit_min = item.visit_duration_min
            day_distance = sum(segment.distance_m for segment in day_segments)
            day_duration_s = sum(segment.duration_s for segment in day_segments)
            daily_plan.append({
                "date": day.date.isoformat(),
                "theme": day.theme,
                "overview": day.overview,
                "stops": [
                    {
                        "place_id": item.place_id,
                        "arrival_time": scheduled_arrivals[index],
                        "visit_duration_min": item.visit_duration_min,
                        "notes": item.notes,
                        "schedule_is_suggestion": True,
                        "place_name": places[item.place_id].name,
                        "place_category": places[item.place_id].category,
                    }
                    for index, item in enumerate(day.stops)
                ],
                "notes": day.notes,
                "route_support": (
                    "unsupported_transport" if not use_walking_routes
                    else "provider_walking" if day_segments
                    else "no_interplace_route"
                ),
                "route_distance_m": day_distance if use_walking_routes else None,
                "route_duration_s": day_duration_s if use_walking_routes else None,
                "route_provider_names": sorted({segment.provider_name for segment in day_segments}),
                "is_mock": any(segment.is_mock for segment in day_segments),
                "route_evidence": [
                    item for item in route_evidence if item["date"] == day.date.isoformat()
                ],
            })
        self._route_evidence_by_task[task_id] = route_evidence
        return all_specs, route_segments, daily_plan, is_mock

    def route_evidence_for_task(self, task_id: str) -> list[dict[str, Any]]:
        """Return per-leg evidence from the latest bounded route planning call."""
        return list(self._route_evidence_by_task.get(task_id, []))

    async def _calculate_through_registry(
        self,
        request: RouteRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
        task_id: str | None = None,
    ) -> RouteResponse:
        result = await self.registry.execute(
            self.tool_name,
            {
                "request": request.model_dump(mode="json"),
                "request_id": request_id,
                "correlation_id": correlation_id,
            },
            ToolExecutionContext(
                task_id=task_id or "route-planning", request_id=request_id or "route-planning",
                correlation_id=correlation_id or "route-planning", actor=self.name,
                permissions={"routing:walking"},
            ),
        )
        self._last_route_invocation_by_task[task_id or "route-planning"] = result.record.invocation_id
        return result.output.route

    @staticmethod
    def _build_tool(provider: RoutingProvider):
        async def execute(arguments: WalkingRouteToolInput, _context: ToolExecutionContext) -> WalkingRouteToolOutput:
            route = await provider.calculate_route(
                arguments.request,
                request_id=arguments.request_id,
                correlation_id=arguments.correlation_id,
            )
            return WalkingRouteToolOutput(route=route)

        return execute

    def _load_skill(self) -> None:
        skill = self.skill_loader.load("route_agent", agent_name=self.name)
        self.skill_version = skill.metadata.version


class RouteCritic:
    """Reject any plan that lacks explicit choices or provider-backed valid legs."""

    def review(
        self,
        plan: PlannedItinerary,
        *,
        expected_leg_count: int,
        expected_pairs: list[tuple[str, str]] | None = None,
    ) -> list[str]:
        findings: list[str] = []
        if len(plan.route_segments) != expected_leg_count:
            findings.append(
                f"Every adjacent stop pair must have one measured walking route. "
                f"Expected {expected_leg_count} route legs, received {len(plan.route_segments)}."
            )
        if expected_pairs is None:
            expected_pairs = list(zip(
                [stop.place_id for stop in plan.stops],
                [stop.place_id for stop in plan.stops][1:],
            ))
        actual_pairs = [(leg.from_place_id, leg.to_place_id) for leg in plan.route_segments]
        if actual_pairs != expected_pairs:
            findings.append(
                "Route legs must connect each adjacent stop pair in itinerary order. "
                f"Expected pairs: {expected_pairs}. Actual pairs: {actual_pairs}."
            )
        for leg in plan.route_segments:
            if leg.distance_m < 0 or leg.duration_s < 0:
                findings.append("Route distance and duration must be non-negative provider values.")
            if len(leg.geometry) < 2:
                findings.append("Every walking route must contain at least two provider geometry points.")
            if not leg.provider_name.strip():
                findings.append("A route leg must identify its Provider.")
            if any(point.coordinate_system != leg.coordinate_system for point in leg.geometry):
                findings.append("Route geometry must use one declared coordinate system.")
            if leg.distance_m == 0 and leg.from_place_id != leg.to_place_id:
                findings.append("A route between distinct places must report provider distance.")
        return findings


class ItinerarySuperAgent:
    """Coordinate Route Agent planning, deterministic Critic, and E1 commits."""

    def __init__(
        self,
        session: Session,
        *,
        provider: RoutingProvider,
        registry: ToolRegistry,
        skill_loader: SkillsLoader,
        super_agent_loop=None,
        itinerary_service: ItineraryService | None = None,
    ) -> None:
        self.session = session
        self.registry = registry
        self.super_agent_loop = super_agent_loop
        self.route_agent = RouteAgent(session, provider, registry, skill_loader)
        self.critic = RouteCritic()
        self.itineraries = itinerary_service or ItineraryService(session)

    async def create_initial(
        self,
        raw_input: dict[str, Any],
        *,
        actor_id: str,
        request_id: str,
        correlation_id: str,
    ) -> ItinerarySnapshot:
        request = InitialItineraryInput.model_validate(raw_input)
        plan = await self.route_agent.plan_initial(
            request, request_id=request_id, correlation_id=correlation_id,
            task_id=str(uuid4()),
        )
        findings = self.critic.review(plan, expected_leg_count=max(0, len(plan.stops) - 1))
        if findings:
            raise ItineraryInvariantError("Route Critic rejected initial itinerary: " + " ".join(findings))
        return self.itineraries.create_trip(
            owner_id=actor_id, city_id=request.city_id, title=request.title,
            selected_place_ids=request.selected_place_ids, travel_mode="walking",
            time_budget_min=request.time_budget_min, start_location=request.start_location,
            route_segments=plan.route_segments,
        )

    async def propose_addition(
        self,
        itinerary_id: str,
        place_id: str,
        *,
        actor_id: str,
        expected_revision: int,
        request_id: str,
        correlation_id: str,
        exploration_id: str | None = None,
        planned_plan: PlannedItinerary | None = None,
    ) -> ItineraryWorkflowResult:
        current = self.itineraries.get_current(itinerary_id)
        if current.state_revision != expected_revision:
            raise ItineraryConflict("The itinerary changed concurrently. Reload and retry.")
        if exploration_id and self.session.get(ExplorationSession, exploration_id) is not None:
            ExplorationCatalogService(self.session).ensure_discovered_place(exploration_id, place_id)
            self.session.commit()
            self.itineraries.select_discovered_place(exploration_id, place_id)
        self.itineraries.record_user_selection(
            itinerary_id, place_id, actor_id=actor_id, exploration_id=exploration_id,
        )
        task_id = str(uuid4())
        loop_record = None
        planned_daily_plan: list[dict[str, Any]] = []
        if planned_plan is not None or self.super_agent_loop is None:
            if planned_plan is not None:
                planned = planned_plan
            elif current.daily_plan:
                addition_days = self._days_with_added_place(current, place_id)
                stops, route_segments, planned_daily_plan, is_mock = await self.route_agent.plan_multiday(
                    addition_days,
                    travel_preference=self._travel_preference(current),
                    pace=(current.planning_request or {}).get("pace", "moderate"),
                    auto_schedule=True,
                    protected_place_ids={
                        stop.place_id for stop in current.stops
                        if stop.is_locked or stop.status.value in {"completed", "in_progress"}
                    },
                    preserved_route_segments=current.route_segments,
                    request_id=request_id,
                    correlation_id=correlation_id,
                    task_id=task_id,
                )
                planned = PlannedItinerary(
                    stops=stops,
                    route_segments=route_segments,
                    total_distance_m=sum(item.distance_m for item in route_segments),
                    total_duration_s=sum(item.duration_s for item in route_segments),
                    is_mock=is_mock,
                )
            else:
                planned = await self.route_agent.plan_addition(
                    itinerary_id, place_id, request_id=request_id,
                    correlation_id=correlation_id, task_id=task_id,
                )
            planned = self._preserve_stop_state(current, planned)
            planned = self._mark_discovery_selection(planned, place_id, exploration_id)
        else:
            planned_holder: dict[str, PlannedItinerary] = {}
            daily_plan_holder: dict[str, list[dict[str, Any]]] = {}

            async def run_route_agent(arguments, _context) -> AgentLoopChildResult:
                if arguments.get("place_id") != place_id:
                    raise ValueError("Route Agent must plan the explicitly selected place.")
                if current.daily_plan:
                    addition_days = self._days_with_added_place(current, place_id)
                    stops, route_segments, daily_plan, is_mock = await self.route_agent.plan_multiday(
                        addition_days,
                        travel_preference=self._travel_preference(current),
                        pace=(current.planning_request or {}).get("pace", "moderate"),
                        auto_schedule=True,
                        protected_place_ids={
                            stop.place_id for stop in current.stops
                            if stop.is_locked or stop.status.value in {"completed", "in_progress"}
                        },
                        preserved_route_segments=current.route_segments,
                        request_id=request_id,
                        correlation_id=correlation_id,
                        task_id=task_id,
                    )
                    route_plan = PlannedItinerary(
                        stops=stops,
                        route_segments=route_segments,
                        total_distance_m=sum(item.distance_m for item in route_segments),
                        total_duration_s=sum(item.duration_s for item in route_segments),
                        is_mock=is_mock,
                    )
                    daily_plan_holder["value"] = daily_plan
                else:
                    route_plan = await self.route_agent.plan_addition(
                        itinerary_id, place_id, request_id=request_id,
                        correlation_id=correlation_id, task_id=task_id,
                    )
                selected_plan = self._preserve_stop_state(current, route_plan)
                selected_plan = self._mark_discovery_selection(selected_plan, place_id, exploration_id)
                selected_daily_plan = daily_plan_holder.get("value", current.daily_plan)
                self.itineraries.validate_proposal(VersionProposal(
                    itinerary_id=itinerary_id,
                    expected_revision=expected_revision,
                    stops=selected_plan.stops,
                    route_segments=selected_plan.route_segments,
                    created_by="route_agent",
                    change_reason=f"User {actor_id} selected place {place_id}",
                    travel_mode=current.travel_mode,
                    created_reason=ItineraryChangeReason.PLACE_ADDED,
                    daily_plan=selected_daily_plan,
                ))
                expected_pairs = self._daily_pairs(selected_daily_plan) if selected_daily_plan else None
                findings = []
                if self._travel_preference(current) == "walking":
                    findings = self.critic.review(
                        selected_plan,
                        expected_leg_count=(len(expected_pairs) if expected_pairs is not None else max(0, len(selected_plan.stops) - 1)),
                        expected_pairs=expected_pairs,
                    )
                if findings:
                    raise ItineraryInvariantError("Route Critic rejected candidate: " + " ".join(findings))
                planned_holder["plan"] = selected_plan
                if selected_daily_plan:
                    daily_plan_holder["value"] = selected_daily_plan
                route_summary = (
                    f"Route Agent planned {len(selected_plan.stops)} selected stops across "
                    f"{len(selected_plan.route_segments)} provider-backed walking legs."
                    if self._travel_preference(current) == "walking" and selected_daily_plan
                    else (
                        f"Route Agent returned {len(selected_plan.stops)} stops with measured walking legs, "
                        "but no dated schedule was available."
                        if self._travel_preference(current) == "walking"
                        else (
                            f"Route Agent scheduled {len(selected_plan.stops)} selected stops across "
                            "the requested dates; this transport mode has no configured route Provider."
                            if selected_daily_plan
                            else "Route Agent returned no dated schedule because this transport mode has no configured route Provider."
                        )
                    )
                )
                return AgentLoopChildResult(
                    summary=route_summary,
                    result={
                        "days": selected_daily_plan,
                        "place_ids": [stop.place_id for stop in selected_plan.stops],
                        "route_leg_count": len(selected_plan.route_segments),
                        "route_legs": self.route_agent.route_evidence_for_task(task_id),
                        "total_distance_m": selected_plan.total_distance_m,
                        "total_duration_s": selected_plan.total_duration_s,
                        "is_mock": selected_plan.is_mock,
                        "unsupported_transport": self._travel_preference(current) != "walking",
                        "deterministic_route_critic": (
                            "accepted" if self._travel_preference(current) == "walking" else "not_required"
                        ),
                    },
                    provider_name="route_agent",
                    is_mock=selected_plan.is_mock,
                    loaded_skills=[{
                        "name": self.route_agent.name,
                        "version": self.route_agent.skill_version or "unknown",
                    }],
                )

            loop_record = await self.super_agent_loop.run(AgentTask(
                task_id=task_id,
                request_id=request_id,
                correlation_id=correlation_id,
                instruction=(
                    "Prepare a candidate itinerary after the user explicitly selected the supplied place. "
                    "Call route_agent with exactly that place_id, review its evidence, and finish only "
                    "after the Critic accepts. Do not invent coordinates, routes, distance, or duration."
                ),
                context={
                    "itinerary_id": itinerary_id,
                    "current_version": current.version_number,
                    "current_state_revision": current.state_revision,
                    "current_stop_ids": [stop.place_id for stop in current.stops],
                    "explicitly_selected_place_id": place_id,
                    "exploration_id": exploration_id,
                },
                allowed_agent_names={RouteAgent.name},
                required_agent_names={RouteAgent.name},
                finish_after_approved_action=True,
            ), agents={RouteAgent.name: run_route_agent})

            if (
                loop_record.loop_state is None
                or loop_record.loop_state.status != AgentLoopStatus.SUCCEEDED
                or "plan" not in planned_holder
            ):
                loop_state = loop_record.loop_state
                return ItineraryWorkflowResult(
                    workflow={
                        "orchestrator": "super_agent_loop",
                        "route_agent": RouteAgent.name,
                        "critic": "workflow_critic_agent_and_deterministic_route_critic",
                        "task_id": task_id,
                        "request_id": request_id,
                        "correlation_id": correlation_id,
                        "status": "loop_failed",
                        "loop_status": loop_state.status.value if loop_state else "failed",
                        "terminal_reason": loop_state.terminal_reason.value if loop_state and loop_state.terminal_reason else "agent_failed",
                        "loop_trace": loop_state.trace_payload() if loop_state else None,
                        "agent_invocations": [item.model_dump(mode="json") for item in loop_record.agent_invocations],
                        "tool_invocations": loop_record.tool_invocations,
                        "critic_findings": loop_state.critic_findings if loop_state else [],
                        "is_mock": any(item.is_mock for item in loop_state.execution_results) if loop_state else False,
                    },
                    current=current,
                    candidate=None,
                    change=ItineraryChangeSummary(),
                )
            planned = planned_holder["plan"]
            planned_daily_plan = daily_plan_holder.get("value", current.daily_plan)
        proposal = VersionProposal(
            itinerary_id=itinerary_id,
            expected_revision=expected_revision,
            stops=planned.stops,
            route_segments=planned.route_segments,
            created_by="route_agent",
            change_reason=f"User {actor_id} selected place {place_id}",
            travel_mode=current.travel_mode,
            created_reason=ItineraryChangeReason.PLACE_ADDED,
            planning_request=current.planning_request,
            daily_plan=planned_daily_plan or current.daily_plan,
            source_version_number=current.version_number,
        )
        # E1 validates explicit selection, protected stops, and revision before Critic approval.
        self.itineraries.validate_proposal(proposal)
        expected_pairs = self._daily_pairs(planned_daily_plan) if planned_daily_plan else None
        findings = []
        if self._travel_preference(current) == "walking":
            findings = self.critic.review(
                planned,
                expected_leg_count=(len(expected_pairs) if expected_pairs is not None else max(0, len(planned.stops) - 1)),
                expected_pairs=expected_pairs,
            )
        if findings:
            raise ItineraryInvariantError("Route Critic rejected candidate: " + " ".join(findings))
        candidate = self.itineraries.propose(proposal)
        change = self._compare(current, candidate)
        return ItineraryWorkflowResult(
            workflow={
                "orchestrator": "super_agent_loop" if loop_record else "itinerary_super_agent",
                "route_agent": RouteAgent.name,
                "loaded_skills": [{"name": "route_agent", "version": self.route_agent.skill_version}],
                "critic": "deterministic_route_critic",
                "task_id": task_id,
                "request_id": request_id,
                "correlation_id": correlation_id,
                "status": "awaiting_user_confirmation",
                "is_mock": planned.is_mock,
                "tool_invocations": [record.model_dump(mode="json") for record in self.registry.execution_records
                                     if record.name == RouteAgent.tool_name and record.correlation_id == correlation_id],
                **({
                    "loop_status": loop_record.loop_state.status.value,
                    "terminal_reason": loop_record.loop_state.terminal_reason.value if loop_record.loop_state.terminal_reason else None,
                    "loop_trace": loop_record.loop_state.trace_payload(),
                    "agent_invocations": [item.model_dump(mode="json") for item in loop_record.agent_invocations],
                    "critic_findings": loop_record.loop_state.critic_findings,
                } if loop_record and loop_record.loop_state else {}),
            },
            current=current,
            candidate=candidate,
            change=change,
        )

    @staticmethod
    def _mark_discovery_selection(
        plan: PlannedItinerary,
        place_id: str,
        exploration_id: str | None,
    ) -> PlannedItinerary:
        if exploration_id is None:
            return plan
        return PlannedItinerary(
            stops=[
                stop.model_copy(update={"selection_source": SelectionSource.DISCOVERY})
                if stop.place_id == place_id else stop
                for stop in plan.stops
            ],
            route_segments=plan.route_segments,
            total_distance_m=plan.total_distance_m,
            total_duration_s=plan.total_duration_s,
            is_mock=plan.is_mock,
        )

    async def propose_route_update_after_arrival(
        self,
        itinerary_id: str,
        anchor_place_id: str,
        *,
        expected_revision: int,
        request_id: str,
        correlation_id: str,
    ) -> ItineraryWorkflowResult:
        """Prepare a Critic-reviewed route candidate while retaining E1 confirmation."""
        current = self.itineraries.get_current(itinerary_id)
        if current.state_revision != expected_revision:
            raise ItineraryConflict("The itinerary changed concurrently. Reload it and retry.")
        task_id = str(uuid4())
        planned = await self.route_agent.plan_remaining(
            current, anchor_place_id,
            request_id=request_id, correlation_id=correlation_id, task_id=task_id,
        )
        proposal = VersionProposal(
            itinerary_id=itinerary_id,
            expected_revision=expected_revision,
            stops=planned.stops,
            route_segments=planned.route_segments,
            created_by="route_agent",
            change_reason=f"Remaining routes recalculated after arrival at {anchor_place_id}",
            travel_mode=current.travel_mode,
            created_reason=ItineraryChangeReason.ROUTE_UPDATED,
            planning_request=current.planning_request,
            daily_plan=current.daily_plan,
        )
        self.itineraries.validate_proposal(proposal)
        findings = self.critic.review(planned, expected_leg_count=max(0, len(planned.stops) - 1))
        if findings:
            raise ItineraryInvariantError("Route Critic rejected arrival update: " + " ".join(findings))
        candidate = self.itineraries.propose(proposal)
        return ItineraryWorkflowResult(
            workflow={
                "orchestrator": "itinerary_super_agent",
                "route_agent": RouteAgent.name,
                "loaded_skills": [{"name": "route_agent", "version": self.route_agent.skill_version}],
                "critic": "deterministic_route_critic",
                "task_id": task_id,
                "request_id": request_id,
                "correlation_id": correlation_id,
                "status": "awaiting_user_confirmation",
                "is_mock": planned.is_mock,
                "reason": "arrival_route_update",
            },
            current=current,
            candidate=candidate,
            change=self._compare(current, candidate),
        )

    def accept(self, itinerary_id: str, *, actor_id: str, expected_revision: int) -> ItinerarySnapshot:
        return self.itineraries.accept(itinerary_id, actor_id=actor_id, expected_revision=expected_revision)

    def reject(self, itinerary_id: str, *, actor_id: str, expected_revision: int, note: str | None = None) -> ItinerarySnapshot:
        return self.itineraries.reject(itinerary_id, actor_id=actor_id, expected_revision=expected_revision, note=note)

    def undo(self, itinerary_id: str, *, actor_id: str, expected_revision: int) -> ItinerarySnapshot:
        return self.itineraries.undo(itinerary_id, actor_id=actor_id, expected_revision=expected_revision)

    @staticmethod
    def _travel_preference(current: ItinerarySnapshot) -> str:
        """Use the original planning preference when rebuilding a dated candidate."""
        if current.planning_request:
            return str(current.planning_request.get("travel_preference") or current.travel_mode)
        return current.travel_mode

    @staticmethod
    def _preserve_stop_state(current: ItinerarySnapshot, planned: PlannedItinerary) -> PlannedItinerary:
        """Carry completed, in-progress, locked, and user selection state into an additive candidate."""
        previous = {stop.place_id: stop for stop in current.stops}
        stops = []
        for stop in planned.stops:
            existing = previous.get(stop.place_id)
            if existing is None:
                stops.append(stop.model_copy(update={
                    "selection_source": SelectionSource.USER,
                    "added_by": "user",
                    "original_user_selection": False,
                }))
                continue
            stops.append(stop.model_copy(update={
                "status": existing.status,
                "is_locked": existing.is_locked,
                "original_user_selection": existing.original_user_selection,
                "selection_source": existing.selection_source,
                "added_by": existing.added_by,
                "completed_at": existing.completed_at,
            }))
        return PlannedItinerary(
            stops=stops,
            route_segments=planned.route_segments,
            total_distance_m=planned.total_distance_m,
            total_duration_s=planned.total_duration_s,
            is_mock=planned.is_mock,
        )

    @staticmethod
    def _daily_pairs(daily_plan: list[dict[str, Any]]) -> list[tuple[str, str]]:
        """Return only route legs that belong to the same dated day."""
        return [
            (left["place_id"], right["place_id"])
            for day in daily_plan
            for left, right in zip(day.get("stops", []), day.get("stops", [])[1:])
        ]

    @staticmethod
    def _days_with_added_place(current: ItinerarySnapshot, place_id: str) -> list[PlannedDayInput]:
        """Insert a newly selected place into the first day of a dated plan.

        Existing stop order and protected stops are retained. Route planning then
        measures only the adjacent pairs inside each day, which matches the
        route segments stored for a multi-day itinerary.
        """
        source_days = current.daily_plan
        existing_ids = {
            stop.get("place_id")
            for day in source_days
            for stop in day.get("stops", [])
        }
        if place_id in existing_ids:
            raise ItineraryInvariantError("The selected place is already in the itinerary")

        protected_ids = {
            stop.place_id for stop in current.stops
            if stop.is_locked or stop.status.value in {"completed", "in_progress"}
        }
        normalized: list[dict[str, Any]] = []
        for day in source_days:
            normalized.append({
                "date": day["date"],
                "theme": day.get("theme", "行程调整"),
                "overview": "按当前地点顺序安排一日候选行程，新增地点将通过真实路线重新计算。",
                "notes": "",
                "stops": [
                    {
                        "place_id": stop["place_id"],
                        "arrival_time": stop.get("arrival_time", "09:00"),
                        "visit_duration_min": stop.get("visit_duration_min", 60),
                        "notes": "",
                    }
                    for stop in day.get("stops", [])
                ],
            })

        represented_ids = {
            stop["place_id"] for day in normalized for stop in day["stops"]
        }
        missing_ids = [stop.place_id for stop in current.stops if stop.place_id not in represented_ids]
        if missing_ids:
            normalized[0]["stops"].extend({
                "place_id": missing_id,
                "arrival_time": "09:00",
                "visit_duration_min": 60,
                "notes": "根据当前行程补回",
            } for missing_id in missing_ids)

        first_stops = normalized[0]["stops"]
        protected_indices = [
            index for index, stop in enumerate(first_stops)
            if stop["place_id"] in protected_ids
        ]
        insertion_index = max(protected_indices) + 1 if protected_indices else len(first_stops)
        first_stops.insert(insertion_index, {
            "place_id": place_id,
            "arrival_time": "09:00",
            "visit_duration_min": 60,
            "notes": "",
        })
        return [PlannedDayInput.model_validate(day) for day in normalized]

    @staticmethod
    def _compare(current: ItinerarySnapshot, candidate: ItinerarySnapshot) -> ItineraryChangeSummary:
        old_ids = [stop.place_id for stop in current.stops]
        new_ids = [stop.place_id for stop in candidate.stops]
        old_distance = sum(segment.distance_m or 0 for segment in current.route_segments) if current.route_segments else None
        new_distance = sum(segment.distance_m or 0 for segment in candidate.route_segments) if candidate.route_segments else None
        old_duration = sum(segment.duration_s or 0 for segment in current.route_segments) if current.route_segments else None
        new_duration = sum(segment.duration_s or 0 for segment in candidate.route_segments) if candidate.route_segments else None
        return ItineraryChangeSummary(
            added_place_ids=[place_id for place_id in new_ids if place_id not in old_ids],
            removed_place_ids=[place_id for place_id in old_ids if place_id not in new_ids],
            moved_place_ids=[place_id for place_id in old_ids if place_id in new_ids and old_ids.index(place_id) != new_ids.index(place_id)],
            old_distance_m=old_distance, new_distance_m=new_distance,
            distance_delta_m=new_distance - old_distance if new_distance is not None and old_distance is not None else None,
            old_duration_s=old_duration, new_duration_s=new_duration,
            duration_delta_s=new_duration - old_duration if new_duration is not None and old_duration is not None else None,
        )


def build_itinerary_workflow(session: Session, runtime) -> ItinerarySuperAgent:
    """Bind the shared Agent Runtime Provider, Skills, and Tool Registry to E1."""
    return ItinerarySuperAgent(
        session,
        provider=runtime.routing_provider,
        registry=runtime.registry,
        skill_loader=runtime.skills,
        super_agent_loop=runtime.orchestrator,
    )
