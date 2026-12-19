"""LLM Provider configuration, structural output, retry bounds, and failures."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from httpx import Request, Response
from openai import AuthenticationError, BadRequestError, RateLimitError

from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.agents.schemas import WorkflowReview
from city_quest.providers.contracts import StructuredGenerationRequest
from city_quest.providers.llm.factory import build_llm_provider
from city_quest.providers.llm.openai_adapter import OpenAIProvider


class SampleOutput(BaseModel):
    answer: str
    count: int


class FakeCompletions:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls = 0
        self.requests = []

    async def parse(self, **kwargs):
        self.calls += 1
        self.requests.append(kwargs)
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class FakeClient:
    def __init__(self, responses) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(responses))

    async def close(self) -> None:
        return None


def _request() -> StructuredGenerationRequest:
    return StructuredGenerationRequest(
        agent_name="sample_agent",
        role="Return structured test output.",
        task="Summarize provided values.",
        context={"fact": "only supplied data"},
        system_instructions="Do not invent facts.",
    )


def _completion(parsed):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed))],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=7),
        _request_id="provider-request-1",
    )


def test_provider_factory_returns_explicit_unconfigured_provider_without_api_key(monkeypatch) -> None:
    monkeypatch.delenv("CITYQUEST_OPENAI_API_KEY", raising=False)
    provider = build_llm_provider(Settings(_env_file=None, llm_provider="openai"))
    assert provider.name == "openai"
    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.generate_structured(_request(), SampleOutput))
    assert error.value.code == ErrorCode.PROVIDER_NOT_CONFIGURED
    assert error.value.status_code == 503


def test_openai_adapter_returns_schema_validated_output_and_call_record() -> None:
    settings = Settings(_env_file=None, llm_provider="openai", openai_api_key="unit-test-key")
    client = FakeClient([_completion({"answer": "measured", "count": 2})])
    provider = OpenAIProvider(settings, client=client)

    result = asyncio.run(provider.generate_structured(_request(), SampleOutput))

    assert isinstance(result.output, SampleOutput)
    assert result.output.answer == "measured"
    assert result.call.provider_name == "openai"
    assert result.call.provider_request_id == "provider-request-1"
    assert result.call.input_tokens == 12
    assert result.call.output_tokens == 7
    assert result.call.is_mock is False
    assert result.call.attempts == 1


def test_openai_adapter_does_not_repeat_task_instruction_in_context() -> None:
    settings = Settings(_env_file=None, llm_provider="openai", openai_api_key="unit-test-key")
    request = _request().model_copy(update={
        "task": "Do not repeat this task in the context.",
        "context": {
            "instruction": "Do not repeat this task in the context.",
            "fact": "preserve this fact",
        },
    })
    client = FakeClient([_completion({"answer": "ok", "count": 1})])
    provider = OpenAIProvider(settings, client=client)

    asyncio.run(provider.generate_structured(request, SampleOutput))

    user_message = client.chat.completions.requests[0]["messages"][1]["content"]
    assert user_message.count("Do not repeat this task in the context.") == 1
    assert '"fact": "preserve this fact"' in user_message
    assert '"instruction"' not in user_message


def test_openai_adapter_retries_only_within_configured_bound(caplog) -> None:
    caplog.set_level("INFO")
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_max_retries=1,
        llm_retry_backoff_seconds=0,
    )
    client = FakeClient([TimeoutError("transient"), _completion({"answer": "retried", "count": 1})])
    provider = OpenAIProvider(settings, client=client)

    result = asyncio.run(provider.generate_structured(_request(), SampleOutput))

    assert result.output.answer == "retried"
    assert result.call.attempts == 2
    assert client.chat.completions.calls == 2
    attempts = [record for record in caplog.records if record.message == "openai_structured_request_attempt"]
    assert [record.attempt_number for record in attempts] == [1, 2]
    assert all(record.attempt_limit == 2 for record in attempts)
    assert all(record.elapsed_ms >= 0 for record in attempts)
    assert all(record.request_timeout_seconds == 30 for record in attempts)
    assert attempts[0].error_code == ErrorCode.PROVIDER_TIMEOUT.value
    assert attempts[0].exception_type == "TimeoutError"
    assert attempts[0].timeout_source == "local_request_timeout"
    assert attempts[0].timeout_stage == "unknown"
    assert attempts[0].retryable is True
    assert attempts[0].final_attempt is False
    assert attempts[1].error_code is None
    assert attempts[1].retryable is False
    assert attempts[1].final_attempt is True


def test_provider_attempt_diagnostics_are_redacted_and_include_remaining_loop_time(caplog) -> None:
    caplog.set_level("INFO")
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_max_retries=0,
    )
    secret_value = "private-user-content-9821"
    request = _request().model_copy(update={
        "task": f"Do not log {secret_value}",
        "context": {"private": secret_value},
        "loop_remaining_seconds": 12.5,
    })
    provider = OpenAIProvider(settings, client=FakeClient([_completion({"answer": "ok", "count": 1})]))

    asyncio.run(provider.generate_structured(request, SampleOutput))

    attempt = next(record for record in caplog.records if record.message == "openai_structured_request_attempt")
    assert attempt.agent_name == "sample_agent"
    assert attempt.remaining_loop_time_ms is not None
    assert attempt.timeout_stage is None
    assert attempt.retryable is False
    assert attempt.final_attempt is True
    assert secret_value not in caplog.text


def test_adapter_records_attempt_cancelled_by_outer_loop_deadline(caplog) -> None:
    caplog.set_level("INFO")

    class SlowCompletions(FakeCompletions):
        async def parse(self, **kwargs):
            self.calls += 1
            self.requests.append(kwargs)
            await asyncio.sleep(1)

    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_timeout_seconds=30,
        llm_max_retries=1,
    )
    client = FakeClient([])
    client.chat.completions = SlowCompletions([])
    provider = OpenAIProvider(settings, client=client)

    async def run_with_outer_deadline():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(
                provider.generate_structured(_request(), SampleOutput),
                timeout=0.01,
            )

    asyncio.run(run_with_outer_deadline())

    attempt = next(record for record in caplog.records if record.message == "openai_structured_request_attempt")
    assert attempt.error_code == "request_cancelled"
    assert attempt.exception_type == "CancelledError"
    assert attempt.timeout_source == "caller_cancelled"
    assert attempt.timeout_stage == "unknown"
    assert attempt.final_attempt is True


def test_openai_adapter_does_not_retry_invalid_schema_responses() -> None:
    settings = Settings(_env_file=None, llm_provider="openai", openai_api_key="unit-test-key", llm_max_retries=2)
    client = FakeClient([_completion({"answer": "missing count"})])
    provider = OpenAIProvider(settings, client=client)

    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.generate_structured(_request(), SampleOutput))
    assert error.value.code == ErrorCode.INVALID_PROVIDER_RESPONSE
    assert error.value.retryable is False
    assert error.value.attempt_count == 1
    assert client.chat.completions.calls == 1


def test_workflow_critic_retries_missing_accepted_once_with_schema_correction(caplog) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_max_retries=1,
        llm_retry_backoff_seconds=0,
    )
    client = FakeClient([
        _completion({"findings": ["The route evidence is incomplete."]}),
        _completion({"accepted": False, "findings": ["The route evidence is incomplete."], "checked_tool_invocations": []}),
    ])
    provider = OpenAIProvider(settings, client=client)
    request = _request().model_copy(update={"agent_name": "workflow_critic_agent"})

    result = asyncio.run(provider.generate_structured(request, WorkflowReview))

    assert result.output.accepted is False
    assert result.call.attempts == 2
    assert client.chat.completions.calls == 2
    correction = client.chat.completions.requests[1]["messages"][0]["content"]
    assert "accepted" in correction
    retry_log = next(item for item in caplog.records if item.message == "critic_structured_response_retry")
    assert "accepted:missing" in retry_log.validation_fields
    assert result.call.is_mock is False


@pytest.mark.parametrize("invalid_accepted", ["yes", 1, None])
def test_workflow_critic_rejects_invalid_accepted_type_after_bounded_retry(invalid_accepted) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_max_retries=1,
        llm_retry_backoff_seconds=0,
    )
    invalid = {"accepted": invalid_accepted, "findings": [], "checked_tool_invocations": []}
    provider = OpenAIProvider(settings, client=FakeClient([_completion(invalid), _completion(invalid)]))
    request = _request().model_copy(update={"agent_name": "workflow_critic_agent"})

    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.generate_structured(request, WorkflowReview))

    assert error.value.code == ErrorCode.INVALID_PROVIDER_RESPONSE
    assert error.value.retryable is False
    assert error.value.attempt_count == 2


@pytest.mark.parametrize(
    ("provider_exception", "expected_code", "expected_status", "retryable"),
    [
        (lambda response: RateLimitError("rate limited", response=response, body={}), ErrorCode.RATE_LIMITED, 429, True),
        (lambda response: AuthenticationError("bad credentials", response=response, body={}), ErrorCode.AUTHENTICATION_FAILED, 502, False),
    ],
)
def test_openai_adapter_classifies_auth_and_rate_limit_errors(
    provider_exception,
    expected_code: ErrorCode,
    expected_status: int,
    retryable: bool,
) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_max_retries=0,
        llm_retry_backoff_seconds=0,
    )
    request = Request("POST", "https://provider.invalid/v1/chat/completions")
    response = Response(expected_status, request=request)
    client = FakeClient([provider_exception(response)])
    provider = OpenAIProvider(settings, client=client)

    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.generate_structured(_request(), SampleOutput))

    assert error.value.code == expected_code
    assert error.value.status_code == expected_status
    assert error.value.retryable is retryable
    assert error.value.attempt_count == 1
    assert client.chat.completions.calls == 1


def test_openai_adapter_logs_safe_http_400_structured_request_details(caplog) -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        openai_model="decision-model",
        openai_base_url="https://relay.example/v1",
        llm_max_retries=0,
    )
    request = Request("POST", "https://relay.example/v1/chat/completions")
    response = Response(400, request=request)
    upstream = BadRequestError(
        "structured output is not supported",
        response=response,
        body={
            "error": {
                "message": "response_format is unsupported for model sk-secret-token",
                "type": "invalid_request_error",
                "code": "unsupported_response_format",
                "param": "response_format",
            }
        },
    )
    provider = OpenAIProvider(settings, client=FakeClient([upstream]))

    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.generate_structured(_request(), SampleOutput))

    assert error.value.code == ErrorCode.INVALID_REQUEST
    record = next(item for item in caplog.records if item.message == "openai_structured_request_rejected")
    assert record.http_status == 400
    assert record.api_endpoint == "https://relay.example/v1/chat/completions"
    assert record.upstream_error_type == "invalid_request_error"
    assert record.upstream_error_code == "unsupported_response_format"
    assert record.upstream_error_param == "response_format"
    assert record.response_format_mode == "chat.completions.parse_pydantic"
    assert record.response_model == "SampleOutput"
    assert "sk-secret-token" not in record.safe_error_message
    assert record.safe_error_message == "Provider rejected the structured request."


def test_openai_adapter_retries_relay_400_that_explicitly_reports_temporary_outage() -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="unit-test-key",
        llm_max_retries=1,
        llm_retry_backoff_seconds=0,
    )
    request = Request("POST", "https://relay.example/v1/chat/completions")
    response = Response(400, request=request)
    temporary_outage = BadRequestError(
        "relay unavailable",
        response=response,
        body={"error": {"message": "upstream service temporarily unavailable, please retry later", "type": "invalid_request_error"}},
    )
    provider = OpenAIProvider(settings, client=FakeClient([
        temporary_outage,
        _completion({"answer": "retried", "count": 1}),
    ]))

    result = asyncio.run(provider.generate_structured(_request(), SampleOutput))

    assert result.output.answer == "retried"
    assert result.call.attempts == 2
