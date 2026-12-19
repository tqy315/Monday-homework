"""Validated settings scoped to this project, never to the legacy sibling."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration loaded only from CITYQUEST_* variables and this project's .env."""

    model_config = SettingsConfigDict(
        env_prefix="CITYQUEST_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./data/city_quest.sqlite3"
    log_level: str = "INFO"
    places_provider: Literal["none", "amap"] = "none"
    routing_provider: Literal["none", "amap"] = "none"
    knowledge_provider: str = "none"
    llm_provider: Literal["none", "openai"] = "none"
    amap_web_service_key: SecretStr | None = Field(default=None, repr=False)
    amap_timeout_seconds: float = Field(default=10, gt=0, le=60)
    amap_max_retries: int = Field(default=2, ge=0, le=3)
    amap_max_calls_per_minute: int = Field(default=30, ge=1, le=10_000)
    amap_max_calls_per_day: int = Field(default=1_000, ge=1, le=1_000_000)
    amap_max_concurrent_requests: int = Field(default=4, ge=1, le=100)
    amap_min_request_interval_seconds: float = Field(default=0.55, ge=0, le=10)
    demo_move_step_m: float = Field(default=10, gt=0, le=100)
    openai_api_key: SecretStr | None = Field(default=None, repr=False)
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str | None = None
    llm_timeout_seconds: float = Field(default=30, gt=0, le=180)
    llm_max_retries: int = Field(default=1, ge=0, le=2)
    llm_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=5)
    super_agent_max_iterations: int = Field(default=8, ge=1, le=8)
    super_agent_max_seconds: float = Field(default=90, gt=0, le=180)

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("log_level must be CRITICAL, ERROR, WARNING, INFO, or DEBUG")
        return normalized

    @field_validator("database_url")
    @classmethod
    def require_sqlite_url(cls, value: str) -> str:
        url = make_url(value)
        if url.get_backend_name() != "sqlite" or not url.database:
            raise ValueError("database_url must be a file-backed SQLite URL")
        return value

    @property
    def sqlalchemy_url(self) -> URL:
        """Resolve relative SQLite paths against CITY QUEST, never the caller's cwd."""
        url = make_url(self.database_url)
        database = url.database
        if database is None or database == ":memory:":
            raise ValueError("A file-backed SQLite database is required")
        database_path = Path(database)
        if not database_path.is_absolute():
            database_path = PROJECT_ROOT / database_path
        return url.set(database=str(database_path.resolve()))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide validated settings instance."""
    return Settings()
