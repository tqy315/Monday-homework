"""Search and read normalized Place records."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from city_quest.db.session import get_db_session
from city_quest.domain.catalog import PlaceSearchInput, PlaceSearchResponse
from city_quest.domain.places import PlaceRecord
from city_quest.services.place_search import PlaceSearchService
from city_quest.services.places import PlaceService

router = APIRouter(prefix="/api/v1/places", tags=["places"])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("", response_model=list[PlaceRecord])
def list_places(city_id: str, session: DbSession) -> list[PlaceRecord]:
    return PlaceService(session).list_city(city_id)


@router.post("/search", response_model=PlaceSearchResponse)
async def search_places(body: PlaceSearchInput, request: Request, session: DbSession):
    return await PlaceSearchService(
        session, request.app.state.agent_runtime.places_provider,
    ).search(
        body,
        request_id=getattr(request.state, "request_id", None),
        correlation_id=getattr(request.state, "request_id", None),
    )


@router.get("/{place_id}", response_model=PlaceRecord)
def get_place_details(place_id: str, session: DbSession) -> PlaceRecord:
    result = PlaceService(session).get(place_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Place not found.")
    return result
