"""OpenAI structured-output adapter with bounded timeout and retry behavior."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import TypeVar
from urllib.parse import urlsplit

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError

from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.providers.contracts import LLMCallRecord, LLMGenerationResult, StructuredGenerationRequest

ResponseT = TypeVar("ResponseT", bound=BaseModel)
logger = logging.getLogger(__name__)


class OpenAIProvider:
    """Call OpenAI Chat Completions parsing without exposing SDK types to agents."""

    name = "openai"

    def __init__(self, settings: Settings, *, client: AsyncOpenAI | None = None) -> None:
        if not settings.openai_api_key and client is None:
            raise ValueError("CITYQUEST_OPENAI_API_KEY is required to create OpenAIProvider")
        options: dict[str, object] = {
            "api_key": settings.openai_api_key.get_secret_value() if settings.openai_api_key else "test-injected-client",
            "timeout": settings.llm_timeout_seconds,
            "max_retries": 0,
        }
        if settings.openai_base_url:
            options["base_url"] = settings.openai_base_url
        self.client = client or AsyncOpenAI(**options)
        self.model = settings.openai_model
        self.base_url = str(settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
        self.timeout_seconds = settings.llm_timeout_seconds
        self.max_retries = settings.llm_max_retries
        self.retry_backoff_seconds = settings.llm_retry_backoff_seconds
        self._http_round_trip_ms: ContextVar[float | None] = ContextVar(
            f"city_quest_{id(self)}_http_round_trip_ms",
            default=None,
        )
        self._attach_http_timing_hooks()

    async def generate_structured(
        self,
        request: StructuredGenerationRequest,
        response_model: type[ResponseT],
    ) -> LLMGenerationResult[ResponseT]:
        """Return validated Pydantic output plus a redacted, auditable call record."""
        started = time.perf_counter()
        request_started_at = datetime.now(timezone.utc).isoformat()
        self._http_round_trip_ms.set(None)
        prompt_context = request.context
        if request.context.get("instruction") == request.task:
            prompt_context = {
                key: value for key, value in request.context.items()
                if key != "instruction"
            }
        call_max_retries = self.max_retries
        attempt_timeout_seconds = self.timeout_seconds
        if request.loop_remaining_seconds is not None:
            remaining = request.loop_remaining_seconds
            attempt_window = self.timeout_seconds + self.retry_backoff_seconds
            attempts_available = max(1, math.floor((remaining + self.retry_backoff_seconds) / attempt_window))
            call_max_retries = min(self.max_retries, attempts_available - 1)
            attempts_for_call = call_max_retries + 1
            attempt_timeout_seconds = min(
                self.timeout_seconds,
                max(0.1, (remaining - call_max_retries * self.retry_backoff_seconds) / attempts_for_call),
            )
        schema_correction: str | None = None
        for attempt_index in range(call_max_retries + 1):
            attempt_started = time.perf_counter()
            attempt_number = attempt_index + 1
            attempt_limit = call_max_retries + 1
            try:
                async with asyncio.timeout(attempt_timeout_seconds):
                    system_content = f"Role: {request.role}\n{request.system_instructions}"
                    if schema_correction:
                        system_content += f"\n\nStructured response correction: {schema_correction}"
                    completion = await self.client.chat.completions.parse(
                        model=self.model,
                        messages=[
                            {
                                "role": "system",
                                "content": system_content,
                            },
                            {
                                "role": "user",
                                "content": (
                                    f"Task: {request.task}\n"
                                    f"Validated context: {json.dumps(prompt_context, ensure_ascii=False, default=str)}"
                                ),
                            },
                        ],
                        response_format=response_model,
                    )
                message = completion.choices[0].message
                parsed = message.parsed
                if parsed is None:
                    raise ProviderError(
                        self.name,
                        ErrorCode.INVALID_PROVIDER_RESPONSE,
                        "The model did not return the requested structured response.",
                        status_code=502,
                        attempt_count=attempt_index + 1,
                    )
                output = response_model.model_validate(parsed)
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started, error_code=None, exception_type=None,
                    retryable=False, final_attempt=True,
                )
                usage = getattr(completion, "usage", None)
                duration_ms = (time.perf_counter() - started) * 1000
                http_round_trip_ms = self._http_round_trip_ms.get()
                logger.info(
                    "openai_structured_request_completed",
                    extra={
                        "agent_name": request.agent_name,
                        "request_stage": "structured_generation",
                        "provider_name": self.name,
                        "model_name": self.model,
                        "request_started_at": request_started_at,
                        "request_completed_at": datetime.now(timezone.utc).isoformat(),
                        "duration_ms": duration_ms,
                        "http_round_trip_ms": http_round_trip_ms,
                        "local_provider_overhead_ms": (
                            max(0, duration_ms - http_round_trip_ms)
                            if http_round_trip_ms is not None else None
                        ),
                        "input_tokens": getattr(usage, "prompt_tokens", None),
                        "output_tokens": getattr(usage, "completion_tokens", None),
                        "input_context_chars": len(json.dumps(prompt_context, ensure_ascii=False, default=str)),
                        "input_task_chars": len(request.task),
                        "input_system_instruction_chars": len(request.system_instructions),
                        "response_schema_chars": len(json.dumps(response_model.model_json_schema(), default=str)),
                        "response_format_mode": "chat.completions.parse_pydantic",
                        "response_model": response_model.__name__,
                        "loop_iteration": request.context.get("loop_iteration"),
                        "retry_attempts": attempt_index + 1,
                        "loop_remaining_seconds": request.loop_remaining_seconds,
                        "call_retry_limit": call_max_retries,
                        "is_mock": False,
                        "request_id": getattr(completion, "_request_id", None),
                    },
                )
                return LLMGenerationResult(
                    output=output,
                    call=LLMCallRecord(
                        provider_name=self.name,
                        model_name=self.model,
                        provider_request_id=getattr(completion, "_request_id", None),
                        duration_ms=duration_ms,
                        attempts=attempt_index + 1,
                        input_tokens=getattr(usage, "prompt_tokens", None),
                        output_tokens=getattr(usage, "completion_tokens", None),
                        status="succeeded",
                        is_mock=False,
                    ),
                )
            except asyncio.CancelledError as error:
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started, error_code="request_cancelled",
                    exception_type=type(error).__name__, retryable=False, final_attempt=True,
                    timeout_source="caller_cancelled",
                )
                raise
            except ProviderError as error:
                will_retry = error.retryable and attempt_index < call_max_retries
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started, error_code=error.code.value,
                    exception_type=type(error).__name__, retryable=error.retryable,
                    final_attempt=not will_retry,
                )
                if will_retry:
                    await self._backoff(attempt_index)
                    continue
                error.attempt_count = attempt_index + 1
                error.elapsed_ms = (time.perf_counter() - started) * 1000
                raise error
            except (asyncio.TimeoutError, APITimeoutError) as error:
                will_retry = attempt_index < call_max_retries
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started, error_code=ErrorCode.PROVIDER_TIMEOUT.value,
                    exception_type=type(error).__name__, retryable=True,
                    final_attempt=not will_retry,
                    timeout_source=("local_request_timeout" if isinstance(error, asyncio.TimeoutError)
                                    else "provider_timeout"),
                )
                provider_error = self._failure(
                    ErrorCode.PROVIDER_TIMEOUT,
                    "The LLM provider request timed out.",
                    status_code=504,
                    retryable=True,
                    attempt=attempt_index + 1,
                    started=started,
                )
                if will_retry:
                    await self._backoff(attempt_index)
                    continue
                raise provider_error from error
            except (APIConnectionError, InternalServerError, RateLimitError) as error:
                if isinstance(error, RateLimitError):
                    code = ErrorCode.RATE_LIMITED
                    message = "The LLM provider rate limit was reached."
                    status_code = 429
                else:
                    code = ErrorCode.PROVIDER_UNAVAILABLE
                    message = "The LLM provider is temporarily unavailable."
                    status_code = 503
                will_retry = attempt_index < call_max_retries
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started, error_code=code.value,
                    exception_type=type(error).__name__, retryable=True,
                    final_attempt=not will_retry,
                )
                provider_error = self._failure(
                    code,
                    message,
                    status_code=status_code,
                    retryable=True,
                    attempt=attempt_index + 1,
                    started=started,
                )
                if will_retry:
                    await self._backoff(attempt_index)
                    continue
                raise provider_error from error
            except AuthenticationError as error:
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started,
                    error_code=ErrorCode.AUTHENTICATION_FAILED.value,
                    exception_type=type(error).__name__, retryable=False, final_attempt=True,
                )
                raise self._failure(
                    ErrorCode.AUTHENTICATION_FAILED,
                    "The LLM provider rejected its configured credentials.",
                    status_code=502,
                    retryable=False,
                    attempt=attempt_index + 1,
                    started=started,
                ) from error
            except BadRequestError as error:
                self._log_request_rejection(error, request, response_model, started, attempt_index + 1)
                if _upstream_temporarily_unavailable(error):
                    will_retry = attempt_index < call_max_retries
                    self._log_attempt(
                        request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                        request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                        attempt_started=attempt_started,
                        error_code=ErrorCode.PROVIDER_UNAVAILABLE.value,
                        exception_type=type(error).__name__, retryable=True,
                        final_attempt=not will_retry,
                    )
                    provider_error = self._failure(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        "The LLM relay reported a temporary upstream service outage.",
                        status_code=503,
                        retryable=True,
                        attempt=attempt_index + 1,
                        started=started,
                    )
                    if will_retry:
                        await self._backoff(attempt_index)
                        continue
                    raise provider_error from error
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started, error_code=ErrorCode.INVALID_REQUEST.value,
                    exception_type=type(error).__name__, retryable=False, final_attempt=True,
                )
                raise self._failure(
                    ErrorCode.INVALID_REQUEST,
                    "The LLM provider rejected the structured request.",
                    status_code=502,
                    retryable=False,
                    attempt=attempt_index + 1,
                    started=started,
                ) from error
            except ValidationError as error:
                validation_fields = _validation_field_summary(error)
                if (
                    request.agent_name == "workflow_critic_agent"
                    and response_model.__name__ == "WorkflowReview"
                    and attempt_index < call_max_retries
                ):
                    self._log_attempt(
                        request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                        request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                        attempt_started=attempt_started,
                        error_code=ErrorCode.INVALID_PROVIDER_RESPONSE.value,
                        exception_type=type(error).__name__, retryable=True, final_attempt=False,
                    )
                    schema_correction = (
                        "The previous response failed Pydantic validation. Correct these field errors and return "
                        "the complete object. Required fields are accepted (boolean), findings (array), and "
                        "checked_tool_invocations (array). Validation errors: "
                        f"{validation_fields}. Do not omit accepted and do not default it to true."
                    )
                    logger.warning(
                        "critic_structured_response_retry",
                        extra={
                            "agent_name": request.agent_name,
                            "request_stage": "structured_response_validation",
                            "provider_name": self.name,
                            "model_name": self.model,
                            "exception_type": type(error).__name__,
                            "validation_fields": validation_fields,
                            "retry_attempts": attempt_index + 1,
                            "loop_remaining_seconds": request.loop_remaining_seconds,
                            "response_model": response_model.__name__,
                            "is_mock": False,
                        },
                    )
                    await self._backoff(attempt_index)
                    continue
                logger.error(
                    "openai_structured_response_validation_failed",
                    extra={
                        "agent_name": request.agent_name,
                        "request_stage": "structured_response_validation",
                        "provider_name": self.name,
                        "model_name": self.model,
                        "exception_type": type(error).__name__,
                        "validation_fields": validation_fields,
                        "retry_attempts": attempt_index + 1,
                        "response_model": response_model.__name__,
                        "is_mock": False,
                    },
                )
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started,
                    error_code=ErrorCode.INVALID_PROVIDER_RESPONSE.value,
                    exception_type=type(error).__name__, retryable=False, final_attempt=True,
                )
                raise self._failure(
                    ErrorCode.INVALID_PROVIDER_RESPONSE,
                    "The LLM response did not match the required schema.",
                    status_code=502,
                    retryable=False,
                    attempt=attempt_index + 1,
                    started=started,
                ) from error
            except APIStatusError as error:
                self._log_attempt(
                    request, attempt_number=attempt_number, attempt_limit=attempt_limit,
                    request_timeout_seconds=attempt_timeout_seconds, call_started=started,
                    attempt_started=attempt_started,
                    error_code=ErrorCode.PROVIDER_UNAVAILABLE.value,
                    exception_type=type(error).__name__, retryable=False, final_attempt=True,
                )
                raise self._failure(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "The LLM provider returned an unsuccessful response.",
                    status_code=503,
                    retryable=False,
                    attempt=attempt_index + 1,
                    started=started,
                ) from error
        raise AssertionError("bounded retry loop exited without a result or provider error")

    def _log_attempt(
        self,
        request: StructuredGenerationRequest,
        *,
        attempt_number: int,
        attempt_limit: int,
        request_timeout_seconds: float,
        call_started: float,
        attempt_started: float,
        error_code: str | None,
        exception_type: str | None,
        retryable: bool,
        final_attempt: bool,
        timeout_source: str | None = None,
    ) -> None:
        """Record safe metadata for one adapter attempt without request contents."""
        remaining_loop_time_ms = None
        if request.loop_remaining_seconds is not None:
            remaining_loop_time_ms = max(
                0.0,
                request.loop_remaining_seconds * 1000 - (time.perf_counter() - call_started) * 1000,
            )
        logger.info(
            "openai_structured_request_attempt",
            extra={
                "agent_name": request.agent_name,
                "attempt_number": attempt_number,
                "attempt_limit": attempt_limit,
                "request_timeout_seconds": request_timeout_seconds,
                "elapsed_ms": (time.perf_counter() - attempt_started) * 1000,
                "remaining_loop_time_ms": remaining_loop_time_ms,
                "error_code": error_code,
                "exception_type": exception_type,
                "timeout_stage": "unknown" if timeout_source else None,
                "timeout_source": timeout_source,
                "retryable": retryable,
                "final_attempt": final_attempt,
                "request_stage": "structured_generation_attempt",
                "provider_name": self.name,
                "model_name": self.model,
                "is_mock": False,
            },
        )

    def _log_request_rejection(
        self,
        error: BadRequestError,
        request: StructuredGenerationRequest,
        response_model: type[BaseModel],
        started: float,
        attempt: int,
    ) -> None:
        """Keep safe upstream 400 evidence without logging prompts or credentials."""
        body = getattr(error, "body", None)
        detail = body.get("error", body) if isinstance(body, dict) else {}
        if not isinstance(detail, dict):
            detail = {}
        endpoint = urlsplit(f"{self.base_url}/chat/completions")
        logger.error(
            "openai_structured_request_rejected",
            extra={
                "provider_name": self.name,
                "request_stage": "http_request",
                "model_name": self.model,
                "api_endpoint": f"{endpoint.scheme}://{endpoint.netloc}{endpoint.path}",
                "http_status": getattr(error, "status_code", None),
                "upstream_error_type": detail.get("type"),
                "upstream_error_code": detail.get("code"),
                "upstream_error_param": detail.get("param"),
                "safe_error_message": "Provider rejected the structured request.",
                "response_format_mode": "chat.completions.parse_pydantic",
                "response_model": response_model.__name__,
                "request_agent_name": request.agent_name,
                "request_context_chars": len(json.dumps(request.context, ensure_ascii=False, default=str)),
                "request_task_chars": len(request.task),
                "request_system_instruction_chars": len(request.system_instructions),
                "response_schema_chars": len(json.dumps(response_model.model_json_schema(), ensure_ascii=False, default=str)),
                "duration_ms": (time.perf_counter() - started) * 1000,
                "retry_attempts": attempt,
                "request_id": getattr(error, "request_id", None),
            },
        )

    async def _backoff(self, attempt_index: int) -> None:
        """Wait within the configured small retry budget before one retry."""
        delay = min(self.retry_backoff_seconds * (2 ** attempt_index), 5.0)
        if delay:
            await asyncio.sleep(delay)

    def _attach_http_timing_hooks(self) -> None:
        """Measure HTTP transport round-trip separately from local adapter work."""
        http_client = getattr(self.client, "_client", None)
        hooks = getattr(http_client, "event_hooks", None)
        if not isinstance(hooks, dict):
            return

        async def on_request(request) -> None:
            request.extensions["city_quest_started_at"] = time.perf_counter()

        async def on_response(response) -> None:
            started = response.request.extensions.pop("city_quest_started_at", None)
            if started is not None:
                self._http_round_trip_ms.set((time.perf_counter() - started) * 1000)

        hooks.setdefault("request", []).append(on_request)
        hooks.setdefault("response", []).append(on_response)

    def _failure(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int,
        retryable: bool,
        attempt: int,
        started: float,
    ) -> ProviderError:
        return ProviderError(
            self.name,
            code,
            message,
            status_code=status_code,
            retryable=retryable,
            attempt_count=attempt,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    async def aclose(self) -> None:
        """Release the SDK HTTP connection pool when the application stops."""
        await self.client.close()


def _validation_field_summary(error: ValidationError) -> str:
    """Return field paths and error types without logging model output values."""
    details = [
        f"{'.'.join(str(part) for part in item.get('loc', [])) or '<root>'}:{item.get('type', 'invalid')}"
        for item in error.errors()[:8]
    ]
    return ", ".join(details) or "<unknown>"


def _upstream_temporarily_unavailable(error: BadRequestError) -> bool:
    """Recognize a relay's explicit temporary-outage message despite its HTTP 400 wrapper."""
    body = getattr(error, "body", None)
    detail = body.get("error", body) if isinstance(body, dict) else {}
    message = str(detail.get("message", "")) if isinstance(detail, dict) else ""
    normalized = message.casefold()
    return (
        "temporarily unavailable" in normalized
        or "暂时不可用" in message
        or "稍后重试" in message
    )
