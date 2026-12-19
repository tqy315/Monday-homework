"""Typed application and provider failures exposed through a stable API shape."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Stable machine-readable error identifiers."""

    PROVIDER_NOT_CONFIGURED = "provider_not_configured"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_TIMEOUT = "provider_timeout"
    INVALID_PROVIDER_RESPONSE = "invalid_provider_response"
    AUTHENTICATION_FAILED = "authentication_failed"
    RATE_LIMITED = "rate_limited"
    INVALID_REQUEST = "invalid_request"
    INVALID_COORDINATES = "invalid_coordinates"
    UNSUPPORTED_COORDINATE_SYSTEM = "unsupported_coordinate_system"
    NO_RESULTS = "no_results"
    ROUTE_NOT_FOUND = "route_not_found"
    DUPLICATE_PLACE = "duplicate_place"
    SERVICE_UNAVAILABLE = "service_unavailable"
    INVALID_LOCATION = "invalid_location"
    STALE_LOCATION = "stale_location"
    EXPLORATION_NOT_FOUND = "exploration_not_found"
    EXPLORATION_CONFLICT = "exploration_conflict"
    INVALID_EXPLORATION_STATE = "invalid_exploration_state"
    ITINERARY_CONFLICT = "itinerary_conflict"
    ITINERARY_INVARIANT = "itinerary_invariant"


class ApplicationError(Exception):
    """Expected request failure with a safe public message and HTTP status."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


class ProviderError(ApplicationError):
    """Failure returned by a Provider Adapter without leaking secret details."""

    def __init__(
        self,
        provider: str,
        code: ErrorCode,
        message: str,
        *,
        status_code: int = 503,
        retryable: bool = False,
        attempt_count: int = 1,
        elapsed_ms: float | None = None,
        provider_request_id: str | None = None,
    ) -> None:
        super().__init__(code, message, status_code=status_code, retryable=retryable)
        self.provider = provider
        self.attempt_count = attempt_count
        self.elapsed_ms = elapsed_ms
        self.provider_request_id = provider_request_id


class ServiceUnavailableError(ApplicationError):
    """Application dependency is unavailable, such as a failed DB readiness probe."""

    def __init__(self, message: str = "A required service is unavailable.") -> None:
        super().__init__(
            ErrorCode.SERVICE_UNAVAILABLE,
            message,
            status_code=503,
            retryable=True,
        )
