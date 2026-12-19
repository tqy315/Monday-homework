"""REST endpoints for exploration positions, trails, and discovery summaries."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from city_quest.db.session import get_db_session
from city_quest.domain.catalog import ExplorationDiscoveryItem, SaveDiscoveryRequest
from city_quest.domain.arrivals import ArrivalEventSnapshot, ArrivalWorkflowResult
from city_quest.domain.exploration import (
    CreateExplorationRequest,
    DemoArrivalTriggerRequest,
    DemoMoveRequest,
    DemoTeleportRequest,
    DevicePositionUpdate,
    ExplorationSessionSnapshot,
    SessionRevisionRequest,
    SwitchExplorationModeRequest,
    TrailPointSnapshot,
)
from city_quest.services.exploration_tracking import ExplorationTrackingService
from city_quest.services.exploration_catalog import ExplorationCatalogService

router = APIRouter(prefix="/api/v1/explorations", tags=["explorations"])
DbSession = Annotated[Session, Depends(get_db_session)]


def _service(request: Request, session: Session) -> ExplorationTrackingService:
    return ExplorationTrackingService(
        session,
        request.app.state.settings,
        request.app.state.agent_runtime.places_provider,
        agent_runtime=request.app.state.agent_runtime,
    )


@router.post("", response_model=ExplorationSessionSnapshot, status_code=status.HTTP_201_CREATED)
def create_exploration(body: CreateExplorationRequest, request: Request, session: DbSession):
    return _service(request, session).create(body)


@router.get("/{session_id}", response_model=ExplorationSessionSnapshot)
def get_exploration(session_id: str, request: Request, session: DbSession):
    return _service(request, session).get(session_id)


@router.get("/{session_id}/trail", response_model=list[TrailPointSnapshot])
def get_exploration_trail(
    session_id: str,
    request: Request,
    session: DbSession,
    after_sequence: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
):
    return _service(request, session).list_trail(
        session_id, after_sequence=after_sequence, limit=limit,
    )


@router.delete("/{session_id}/trail", response_model=dict[str, int | str])
def clear_exploration_trail(session_id: str, request: Request, session: DbSession):
    return _service(request, session).clear_trail(session_id)


@router.get("/{session_id}/arrivals", response_model=list[ArrivalEventSnapshot])
def get_arrival_events(session_id: str, request: Request, session: DbSession):
    return _service(request, session).list_arrivals(session_id)


@router.get("/{session_id}/discoveries", response_model=list[ExplorationDiscoveryItem])
def list_discoveries(session_id: str, session: DbSession, status: str | None = Query(default=None, pattern="^saved$")):
    return ExplorationCatalogService(session).list(
        session_id,
        saved_only=status == "saved",
    )


@router.patch("/{session_id}/discoveries/{place_id}/saved", response_model=ExplorationDiscoveryItem)
def set_discovery_saved(
    session_id: str,
    place_id: str,
    body: SaveDiscoveryRequest,
    session: DbSession,
):
    return ExplorationCatalogService(session).set_saved(session_id, place_id, body.saved)


@router.post("/{session_id}/mode", response_model=ExplorationSessionSnapshot)
def switch_exploration_mode(
    session_id: str,
    body: SwitchExplorationModeRequest,
    request: Request,
    session: DbSession,
):
    return _service(request, session).switch_mode(session_id, body)


@router.post("/{session_id}/position", response_model=ExplorationSessionSnapshot)
async def update_device_position(
    session_id: str,
    body: DevicePositionUpdate,
    request: Request,
    session: DbSession,
):
    return await _service(request, session).update_device_position(
        session_id, body,
        request_id=getattr(request.state, "request_id", None),
        correlation_id=getattr(request.state, "request_id", None),
    )


@router.post("/{session_id}/demo/move", response_model=ExplorationSessionSnapshot)
async def move_demo_position(
    session_id: str,
    body: DemoMoveRequest,
    request: Request,
    session: DbSession,
):
    return await _service(request, session).move_demo(
        session_id, body,
        request_id=getattr(request.state, "request_id", None),
        correlation_id=getattr(request.state, "request_id", None),
    )


@router.post("/{session_id}/demo/pause", response_model=ExplorationSessionSnapshot)
def pause_demo(session_id: str, body: SessionRevisionRequest, request: Request, session: DbSession):
    return _service(request, session).pause_demo(session_id, body)


@router.post("/{session_id}/demo/resume", response_model=ExplorationSessionSnapshot)
def resume_demo(session_id: str, body: SessionRevisionRequest, request: Request, session: DbSession):
    return _service(request, session).resume_demo(session_id, body)


@router.post("/{session_id}/demo/reset", response_model=ExplorationSessionSnapshot)
def reset_demo(session_id: str, body: SessionRevisionRequest, request: Request, session: DbSession):
    return _service(request, session).reset_demo(session_id, body)


@router.post("/{session_id}/demo/teleport", response_model=ExplorationSessionSnapshot)
def teleport_demo(session_id: str, body: DemoTeleportRequest, request: Request, session: DbSession):
    return _service(request, session).teleport_demo(session_id, body)


@router.post("/{session_id}/demo/arrival-trigger", response_model=ArrivalWorkflowResult)
async def trigger_demo_arrival(
    session_id: str,
    body: DemoArrivalTriggerRequest,
    request: Request,
    session: DbSession,
):
    return await _service(request, session).trigger_manual_arrival(
        session_id,
        body.place_id,
        expected_revision=body.expected_revision,
        request_id=getattr(request.state, "request_id", None) or "demo-manual-arrival",
        correlation_id=getattr(request.state, "request_id", None) or "demo-manual-arrival",
    )
