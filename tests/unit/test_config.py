"""Configuration loading, validation, and project-relative path tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from city_quest.core.config import PROJECT_ROOT, Settings


def test_defaults_disable_all_providers_and_require_no_keys(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-read")
    monkeypatch.delenv("CITYQUEST_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CITYQUEST_AMAP_WEB_SERVICE_KEY", raising=False)

    settings = Settings(_env_file=None)

    assert settings.llm_provider == "none"
    assert settings.places_provider == "none"
    assert settings.openai_api_key is None
    assert settings.amap_web_service_key is None
    assert settings.sqlalchemy_url.database == str(PROJECT_ROOT / "data" / "city_quest.sqlite3")


def test_only_city_quest_prefixed_environment_values_are_loaded(monkeypatch) -> None:
    monkeypatch.setenv("CITYQUEST_LOG_LEVEL", "debug")
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    settings = Settings(_env_file=None)
    assert settings.log_level == "DEBUG"


def test_settings_can_load_a_specific_env_file_without_secrets(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.test"
    env_file.write_text("CITYQUEST_APP_ENV=test\nCITYQUEST_LOG_LEVEL=WARNING\n", encoding="utf-8")
    settings = Settings(_env_file=env_file)
    assert settings.app_env == "test"
    assert settings.log_level == "WARNING"


def test_invalid_log_level_and_non_sqlite_database_are_rejected() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, log_level="TRACE")
    with pytest.raises(ValueError):
        Settings(_env_file=None, database_url="postgresql://localhost/cityquest")


def test_relative_database_url_is_anchored_to_project_not_working_directory(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, database_url="sqlite:///./data/separate.sqlite3")
    assert settings.sqlalchemy_url.database == str(PROJECT_ROOT / "data" / "separate.sqlite3")
