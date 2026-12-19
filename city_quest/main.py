"""FastAPI application factory and independent CITY QUEST runtime entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine

from city_quest import __version__
from city_quest.api.errors import install_error_handlers
from city_quest.api.explorations import router as explorations_router
from city_quest.api.health import router as health_router
from city_quest.api.coordinates import router as coordinates_router
from city_quest.api.itineraries import router as itineraries_router
from city_quest.api.places import router as places_router
from city_quest.core.config import Settings, get_settings
from city_quest.core.logging import configure_logging
from city_quest.core.middleware import RequestIdMiddleware
from city_quest.db.session import create_database_engine, create_session_factory
from city_quest.runtime import AgentRuntime


def create_app(settings: Settings | None = None, *, engine: Engine | None = None) -> FastAPI:
    """Compose API, database resources, middleware, and errors for one process."""
    runtime_settings = settings or get_settings()
    configure_logging(runtime_settings.log_level)
    database_engine = engine or create_database_engine(runtime_settings)
    agent_runtime = AgentRuntime(runtime_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await agent_runtime.close()
        database_engine.dispose()

    app = FastAPI(
        title="CITY QUEST API",
        version=__version__,
        description="Backend foundation for CITY QUEST city exploration workflows.",
        lifespan=lifespan,
    )
    app.state.settings = runtime_settings
    app.state.engine = database_engine
    app.state.session_factory = create_session_factory(database_engine)
    app.state.agent_runtime = agent_runtime
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Request-ID"],
    )
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(health_router)
    app.include_router(coordinates_router)
    app.include_router(explorations_router)
    app.include_router(itineraries_router)
    app.include_router(places_router)
    return app


app = create_app()
