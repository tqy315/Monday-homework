"""JSON logging with request context and no implicit request-body logging."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from city_quest.core.ids import request_id_context


class JsonFormatter(logging.Formatter):
    """Serialize a small, stable set of log fields for local and hosted runtimes."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", request_id_context.get()),
        }
        for field in (
            "correlation_id", "exploration_id", "provider_name", "error_code",
            "http_method", "http_route", "http_status", "duration_ms",
            "agent_name", "request_stage", "model_name", "exception_type",
            "safe_error_message", "loop_iteration", "retry_attempts", "retryable",
            "api_endpoint", "upstream_error_type", "upstream_error_code", "upstream_error_param",
            "response_format_mode", "response_model", "request_agent_name",
            "request_context_chars", "request_task_chars", "request_system_instruction_chars",
            "response_schema_chars",
            "requested_place_ids",
            "request_started_at", "request_completed_at", "local_preparation_ms",
            "provider_elapsed_ms", "http_round_trip_ms", "local_provider_overhead_ms",
            "input_context_chars", "input_instruction_chars", "input_task_chars",
            "input_system_instruction_chars", "input_tokens", "output_tokens",
            "is_mock", "timeout_occurred", "super_agent_remaining_seconds",
            "call_retry_limit", "estimated_agent_seconds",
            "loop_remaining_seconds",
        ):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Install one idempotent JSON stream handler on the root logger."""
    root_logger = logging.getLogger()
    if not any(getattr(handler, "_city_quest_handler", False) for handler in root_logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler._city_quest_handler = True  # type: ignore[attr-defined]
        root_logger.addHandler(handler)
    root_logger.setLevel(level)
