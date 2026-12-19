"""Isolated test helpers; all database files live under pytest temporary paths."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def sqlite_url(path: Path) -> str:
    """Build a platform-correct absolute SQLite URL for a temporary test file."""
    return URL.create("sqlite", database=str(path.resolve())).render_as_string(hide_password=False)


def run_migrations(database_path: Path) -> subprocess.CompletedProcess[str]:
    """Run Alembic from outside the project CWD against one explicit temp DB."""
    environment = os.environ.copy()
    environment["CITYQUEST_APP_ENV"] = "test"
    environment["CITYQUEST_DATABASE_URL"] = sqlite_url(database_path)
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(PROJECT_ROOT / "alembic.ini"), "upgrade", "head"],
        cwd=database_path.parent,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def migrated_database(tmp_path: Path) -> Path:
    """Create an isolated SQLite file using the project's real Alembic revision."""
    database_path = tmp_path / "test_city_quest.sqlite3"
    result = run_migrations(database_path)
    assert result.returncode == 0, result.stdout + result.stderr
    return database_path
