"""Read active itinerary data and explicitly confirm route candidates."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from city_quest.db.session import get_db_session
from city_quest.domain.itinerary import InitialItineraryInput, ItinerarySnapshot, ItineraryStatus, ItineraryWorkflowResult
from city_quest.domain.itinerary_modification import (
    AIItineraryRevisionRequest,
    ManualItineraryRevisionRequest,
)
from city_quest.domain.trip_planning import TripPlanningRequest
from city_quest.repositories.discovery import DiscoveryRepository
from city_quest.services.itineraries import ItineraryService

router = APIRouter(prefix="/api/v1/itineraries", tags=["itineraries"])
DbSession = Annotated[Session, Depends(get_db_session)]


class ItineraryConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=1_000)


class PlaceProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(min_length=1, max_length=128)
    expected_revision: int = Field(ge=1)
    exploration_id: str | None = Field(default=None, max_length=36)


class InitialItineraryCreateRequest(InitialItineraryInput):
    exploration_id: str | None = Field(default=None, max_length=36)


@router.post("/ai-plan", response_model=ItineraryWorkflowResult)
async def create_ai_trip_plan(body: TripPlanningRequest, request: Request, session: DbSession):
    """Run a bounded AI planning request and return a candidate for user review."""
    correlation_id = getattr(request.state, "request_id", None) or "ai-trip-plan"
    workflow = request.app.state.agent_runtime.build_trip_planning_workflow(session)
    return await workflow.run(
        body,
        request_id=correlation_id,
        correlation_id=correlation_id,
    )


@router.post("/{itinerary_id}/revisions/ai", response_model=ItineraryWorkflowResult)
async def create_ai_itinerary_revision(
    itinerary_id: str,
    body: AIItineraryRevisionRequest,
    request: Request,
    session: DbSession,
):
    correlation_id = getattr(request.state, "request_id", None) or "ai-itinerary-revision"
    workflow = request.app.state.agent_runtime.build_itinerary_revision_workflow(session)
    return await workflow.ai_revision(
        itinerary_id=itinerary_id,
        actor_id=body.actor_id,
        expected_revision=body.expected_revision,
        base_version_number=body.base_version_number,
        instruction=body.instruction,
        exploration_id=body.exploration_id,
        request_id=correlation_id,
        correlation_id=correlation_id,
    )


@router.post("/{itinerary_id}/revisions/manual", response_model=ItineraryWorkflowResult)
async def create_manual_itinerary_revision(
    itinerary_id: str,
    body: ManualItineraryRevisionRequest,
    request: Request,
    session: DbSession,
):
    correlation_id = getattr(request.state, "request_id", None) or "manual-itinerary-revision"
    workflow = request.app.state.agent_runtime.build_itinerary_revision_workflow(session)
    return await workflow.manual_revision(
        body,
        itinerary_id=itinerary_id,
        exploration_id=body.exploration_id,
        request_id=correlation_id,
        correlation_id=correlation_id,
        visited_place_ids=body.visited_place_ids,
    )


@router.post("", response_model=ItinerarySnapshot, status_code=status.HTTP_201_CREATED)
async def create_itinerary(body: InitialItineraryCreateRequest, request: Request, session: DbSession):
    correlation_id = getattr(request.state, "request_id", None) or "initial-itinerary"
    if body.exploration_id:
        known = {item.place_id for item in DiscoveryRepository(session).list_discoveries(body.exploration_id)}
        service = ItineraryService(session)
        for place_id in body.selected_place_ids:
            if place_id in known:
                service.select_discovered_place(body.exploration_id, place_id)
    workflow = request.app.state.agent_runtime.build_itinerary_workflow(session)
    return await workflow.create_initial(
        body.model_dump(mode="json", exclude={"exploration_id"}),
        actor_id=body.owner_id,
        request_id=correlation_id,
        correlation_id=correlation_id,
    )


@router.get("/{itinerary_id}", response_model=ItinerarySnapshot)
def get_current_itinerary(itinerary_id: str, session: DbSession) -> ItinerarySnapshot:
    return ItineraryService(session).get_current(itinerary_id)


@router.get("/{itinerary_id}/history", response_model=list[ItinerarySnapshot])
def get_itinerary_history(itinerary_id: str, session: DbSession) -> list[ItinerarySnapshot]:
    return ItineraryService(session).get_history(itinerary_id)


@router.post("/{itinerary_id}/places/{place_id}/proposal", response_model=ItineraryWorkflowResult)
async def propose_place(
    itinerary_id: str,
    place_id: str,
    body: PlaceProposalRequest,
    request: Request,
    session: DbSession,
):
    correlation_id = getattr(request.state, "request_id", None) or "itinerary-place-proposal"
    workflow = request.app.state.agent_runtime.build_itinerary_workflow(session)
    return await workflow.propose_addition(
        itinerary_id,
        place_id,
        actor_id=body.actor_id,
        expected_revision=body.expected_revision,
        request_id=correlation_id,
        correlation_id=correlation_id,
        exploration_id=body.exploration_id,
    )


@router.post("/{itinerary_id}/accept", response_model=ItinerarySnapshot)
def accept_itinerary_candidate(
    itinerary_id: str,
    body: ItineraryConfirmationRequest,
    session: DbSession,
) -> ItinerarySnapshot:
    return ItineraryService(session).accept(
        itinerary_id, actor_id=body.actor_id, expected_revision=body.expected_revision,
    )


@router.post("/{itinerary_id}/reject", response_model=ItinerarySnapshot)
def reject_itinerary_candidate(
    itinerary_id: str,
    body: ItineraryConfirmationRequest,
    session: DbSession,
) -> ItinerarySnapshot:
    return ItineraryService(session).reject(
        itinerary_id, actor_id=body.actor_id,
        expected_revision=body.expected_revision, note=body.note,
    )


@router.post("/{itinerary_id}/archive", response_model=ItinerarySnapshot)
def archive_itinerary(
    itinerary_id: str,
    body: ItineraryConfirmationRequest,
    session: DbSession,
) -> ItinerarySnapshot:
    """End the current itinerary while retaining its history and route evidence."""
    return ItineraryService(session).transition_itinerary(
        itinerary_id,
        ItineraryStatus.ARCHIVED,
        expected_revision=body.expected_revision,
    )
