"""Alembic execution, repeatability, and ORM schema equivalence tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from alembic.config import Config
from alembic import command
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL

from city_quest.core.config import PROJECT_ROOT
from city_quest.db.base import Base
from conftest import run_migrations


def test_upgrade_is_repeatable_and_creates_expected_schema(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.sqlite3"
    first = run_migrations(database_path)
    second = run_migrations(database_path)
    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr

    engine = create_engine(URL.create("sqlite", database=str(database_path)))
    try:
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) == {
            "alembic_version", "system_metadata", "places", "place_provider_identities",
            "place_discovery_batches", "place_discoveries", "discovery_session_states",
            "trips", "itineraries", "itinerary_versions", "itinerary_stops",
            "route_segments", "itinerary_user_confirmations", "itinerary_user_place_selections",
            "exploration_sessions",
            "trail_points",
            "arrival_events",
        }
        columns = {column["name"] for column in inspector.get_columns("system_metadata")}
        assert columns == {"key", "value", "created_at", "updated_at"}
        place_columns = {column["name"] for column in inspector.get_columns("places")}
        assert {"provider_name", "provider_place_id", "coordinate_system", "source_name"}.issubset(place_columns)
        trail_columns = {column["name"] for column in inspector.get_columns("trail_points")}
        assert {
            "sequence_number", "coordinate_system", "position_source", "is_mock",
            "captured_at", "received_at", "is_discontinuity",
        }.issubset(trail_columns)
        discovery_state_columns = {
            column["name"] for column in inspector.get_columns("discovery_session_states")
        }
        assert "last_attempted_at" in discovery_state_columns
        discovery_columns = {
            column["name"] for column in inspector.get_columns("place_discoveries")
        }
        assert "is_saved" in discovery_columns
        exploration_columns = {
            column["name"] for column in inspector.get_columns("exploration_sessions")
        }
        assert "itinerary_id" in exploration_columns
        with engine.connect() as connection:
            revision = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            assert revision == "20261219_0010"
            version_columns = {
                column["name"] for column in inspector.get_columns("itinerary_versions")
            }
            assert {"planning_request", "daily_plan", "budget_summary"}.issubset(version_columns)
    finally:
        engine.dispose()


def test_alembic_check_reports_models_match_the_migrated_schema(tmp_path: Path) -> None:
    database_path = tmp_path / "check.sqlite3"
    migration = run_migrations(database_path)
    assert migration.returncode == 0, migration.stdout + migration.stderr

    environment = os.environ.copy()
    environment["CITYQUEST_APP_ENV"] = "test"
    environment["CITYQUEST_DATABASE_URL"] = URL.create(
        "sqlite", database=str(database_path.resolve()),
    ).render_as_string(hide_password=False)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(PROJECT_ROOT / "alembic.ini"), "check"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No new upgrade operations detected" in result.stdout + result.stderr
