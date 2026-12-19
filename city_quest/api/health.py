"""Liveness and database readiness endpoints."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from city_quest.core.errors import ServiceUnavailableError
from city_quest.core.ids import get_request_id
from city_quest.db.session import get_db_session
from city_quest.repositories.health_repository import HealthRepository
from city_quest.services.health_service import HealthService

router = APIRouter(tags=["health"])
DbSession = Annotated[Session, Depends(get_db_session)]


class LivenessResponse(BaseModel):
    """Process liveness response independent of external providers and database."""

    status: Literal["alive"]
    request_id: str


class ReadinessResponse(BaseModel):
    """Readiness response with a verified database dependency state."""

    status: Literal["ready"]
    database: Literal["ready"]
    request_id: str


@router.get("/health/live", response_model=LivenessResponse)
def liveness(request: Request) -> LivenessResponse:
    """Confirm the API process can receive requests without probing dependencies."""
    return LivenessResponse(status="alive", request_id=get_request_id(request))


@router.get("/health/ready", response_model=ReadinessResponse)
@router.get("/health", response_model=ReadinessResponse, include_in_schema=True)
def readiness(request: Request, session: DbSession) -> ReadinessResponse:
    """Run a real SQL query and report not-ready if the database is unavailable."""
    service = HealthService(HealthRepository(session))
    if not service.database_is_ready():
        raise ServiceUnavailableError("The database is not ready. Apply database migrations and retry.")
    return ReadinessResponse(
        status="ready",
        database="ready",
        request_id=get_request_id(request),
    )
