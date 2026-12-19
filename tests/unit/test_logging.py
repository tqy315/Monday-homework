"""Structured logging fields and request-scoped context tests."""

from __future__ import annotations

import json
import logging

from city_quest.core.ids import reset_request_id, set_request_id
from city_quest.core.logging import JsonFormatter


def test_json_formatter_includes_request_id_and_safe_operation_metadata() -> None:
    token = set_request_id("request-log-1")
    try:
        record = logging.LogRecord(
            name="city_quest.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="http_request_completed",
            args=(),
            exc_info=None,
        )
        record.http_method = "GET"
        record.http_route = "/health"
        record.http_status = 200
        record.duration_ms = 1.25
        payload = json.loads(JsonFormatter().format(record))
    finally:
        reset_request_id(token)

    assert payload["request_id"] == "request-log-1"
    assert payload["http_method"] == "GET"
    assert payload["http_route"] == "/health"
    assert payload["http_status"] == 200
    assert payload["duration_ms"] == 1.25
    assert "api_key" not in payload
