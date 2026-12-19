"""HTTP checks for liveness, readiness, consistent errors, and request IDs."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.engine import URL

from city_quest.api.errors import install_error_handlers
from city_quest.core.config import Settings
from city_quest.core.errors import ApplicationError, ErrorCode, ProviderError
from city_quest.core.middleware import RequestIdMiddleware
from city_quest.main import create_app
from city_quest.providers.contracts import Coordinates, RouteRequest
from city_quest.providers.routing.amap import AmapWalkingRoutingProvider


def _settings(database_path: Path) -> Settings:
    database_url = URL.create("sqlite", database=str(database_path.resolve())).render_as_string(hide_password=False)
    return Settings(_env_file=None, app_env="test", database_url=database_url, llm_provider="none")


def test_health_endpoints_report_database_readiness_and_echo_request_id(migrated_database: Path) -> None:
    app = create_app(_settings(migrated_database))
    with TestClient(app) as client:
        response = client.get("/health", headers={"X-Request-ID": "api-check-123"})
        live = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready", "database": "ready", "request_id": "api-check-123",
    }
    assert response.headers["X-Request-ID"] == "api-check-123"
    assert live.status_code == 200
    assert live.json()["status"] == "alive"
    assert live.headers.get("X-Request-ID") == live.json()["request_id"]


def test_health_check_starts_when_routing_is_selected_without_an_amap_key(migrated_database: Path) -> None:
    settings = _settings(migrated_database).model_copy(update={"routing_provider": "amap"})
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert isinstance(app.state.agent_runtime.routing_provider, AmapWalkingRoutingProvider)
    request = RouteRequest(
        origin=Coordinates(longitude=112.9, latitude=28.2, coordinate_system="WGS84"),
        destination=Coordinates(longitude=112.91, latitude=28.21, coordinate_system="WGS84"),
        travel_mode="walking",
    )
    with pytest.raises(ProviderError) as error:
        asyncio.run(app.state.agent_runtime.routing_provider.calculate_route(request))
    assert error.value.code == ErrorCode.PROVIDER_NOT_CONFIGURED


def test_liveness_succeeds_but_readiness_returns_request_scoped_503_before_migration(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path / "not_migrated.sqlite3"))
    with TestClient(app) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready", headers={"X-Request-ID": "db-not-ready"})
    assert live.status_code == 200
    assert ready.status_code == 503
    assert ready.headers["X-Request-ID"] == "db-not-ready"
    assert ready.json()["error"]["code"] == "service_unavailable"
    assert ready.json()["request_id"] == "db-not-ready"


def test_error_handlers_return_safe_validation_and_application_errors() -> None:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)

    @app.get("/typed")
    def typed(value: int) -> dict:
        return {"value": value}

    @app.get("/failure")
    def failure() -> None:
        raise ApplicationError(
            ErrorCode.PROVIDER_NOT_CONFIGURED,
            "No places provider is configured.",
            status_code=503,
        )

    @app.get("/unexpected")
    def unexpected() -> None:
        raise RuntimeError("private implementation detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        invalid = client.get("/typed?value=secret-text", headers={"X-Request-ID": "validation-1"})
        failed = client.get("/failure", headers={"X-Request-ID": "provider-1"})
        unexpected = client.get("/unexpected", headers={"X-Request-ID": "internal-1"})

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert invalid.json()["request_id"] == "validation-1"
    assert "secret-text" not in invalid.text
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "provider_not_configured"
    assert failed.json()["request_id"] == "provider-1"
    assert unexpected.status_code == 500
    assert unexpected.json()["error"]["code"] == "internal_error"
    assert unexpected.json()["request_id"] == "internal-1"
    assert "private implementation detail" not in unexpected.text


def test_unsafe_request_id_is_replaced_with_generated_id() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))
    with TestClient(app) as client:
        response = client.get("/health/live", headers={"X-Request-ID": "bad\r\nid"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == response.json()["request_id"]
    assert response.json()["request_id"] != "bad\r\nid"
