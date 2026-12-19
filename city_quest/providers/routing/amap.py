"""AMap Web Service walking-route adapter with verified GCJ-02 handling."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.providers.contracts import (
    Coordinates,
    ProviderCallRecord,
    RouteRequest,
    RouteResponse,
    RouteStep,
)
from city_quest.providers.places.amap import AmapUsageTracker, install_amap_http_log_redaction

logger = logging.getLogger(__name__)

AMAP_ROUTING_PROVIDER_NAME = "amap_web_service"
AMAP_ROUTING_DOCUMENTATION = "https://lbs.amap.com/api/webservice/guide/api/direction"
AMAP_ROUTING_PATH = "/v3/direction/walking"
AMAP_ROUTING_BASE_URL = "https://restapi.amap.com"


class AmapWalkingRoutingProvider:
    """Calculate real walking routes and retain only sanitized call metadata.

    AMap Web Service accepts GCJ-02 coordinates and returns its walking step
    polylines in GCJ-02. Inputs in WGS84 or BD-09 are converted with the
    existing pinned CoordinateTransformer. Missing credentials fail on call,
    not during application startup.
    """

    name = AMAP_ROUTING_PROVIDER_NAME

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        usage_tracker: AmapUsageTracker | None = None,
        coordinate_transformer: CoordinateTransformer | None = None,
        is_mock: bool = False,
    ) -> None:
        self._key: SecretStr | None = settings.amap_web_service_key
        self._is_mock = is_mock
        install_amap_http_log_redaction()
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.amap_timeout_seconds),
            follow_redirects=False,
        )
        self._owns_client = client is None
        self._max_retries = settings.amap_max_retries
        self._usage = usage_tracker or AmapUsageTracker(
            settings.amap_max_calls_per_minute,
            settings.amap_max_calls_per_day,
        )
        self._transformer = coordinate_transformer or CoordinateTransformer()
        self._concurrency = asyncio.Semaphore(settings.amap_max_concurrent_requests)
        self._min_request_interval = settings.amap_min_request_interval_seconds
        self._request_start_lock = asyncio.Lock()
        self._next_request_start = 0.0

    @property
    def call_records(self) -> list[ProviderCallRecord]:
        """Return bounded call metadata without route coordinates or credentials."""
        return self._usage.records

    @property
    def total_calls_today(self) -> int:
        """Return this adapter's process-local request budget usage."""
        return self._usage.total_calls_today

    async def calculate_route(
        self,
        request: RouteRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> RouteResponse:
        """Request one walking path and normalize ordered steps and GCJ-02 geometry."""
        if request.travel_mode != "walking":
            raise ProviderError(
                self.name,
                ErrorCode.INVALID_REQUEST,
                "AMapWalkingRoutingProvider supports walking routes only.",
                status_code=422,
                retryable=False,
            )
        origin = self._to_gcj02(request.origin)
        destination = self._to_gcj02(request.destination)
        params = {
            "origin": self._format_point(origin),
            "destination": self._format_point(destination),
            "extensions": "all",
            "output": "JSON",
        }
        payload, provider_request_id = await self._request_json(
            params,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        return self._parse_response(
            payload,
            origin=origin,
            destination=destination,
            provider_request_id=provider_request_id,
            is_mock=self._is_mock,
        )

    def _to_gcj02(self, coordinates: Coordinates) -> Coordinates:
        point = GeoPoint(
            longitude=coordinates.longitude,
            latitude=coordinates.latitude,
            coordinate_system=CoordinateSystem(coordinates.coordinate_system),
        )
        converted = self._transformer.convert(point, CoordinateSystem.GCJ02)
        return Coordinates(
            longitude=converted.longitude,
            latitude=converted.latitude,
            coordinate_system=CoordinateSystem.GCJ02.value,
        )

    @staticmethod
    def _format_point(point: Coordinates) -> str:
        return f"{point.longitude:.6f},{point.latitude:.6f}"

    async def _request_json(
        self,
        params: dict[str, Any],
        *,
        request_id: str | None,
        correlation_id: str | None,
    ) -> tuple[dict[str, Any], str | None]:
        if self._key is None or not self._key.get_secret_value():
            self._record(
                status="failed", attempt=1, started=None, error_code=ErrorCode.PROVIDER_NOT_CONFIGURED,
                request_id=request_id, correlation_id=correlation_id,
            )
            raise ProviderError(
                self.name,
                ErrorCode.PROVIDER_NOT_CONFIGURED,
                "CITYQUEST_AMAP_WEB_SERVICE_KEY is not configured.",
                status_code=503,
                retryable=False,
            )

        for attempt in range(1, self._max_retries + 2):
            try:
                self._usage.claim_attempt()
            except ProviderError as error:
                self._record(
                    status="failed", attempt=attempt, started=None, error_code=error.code,
                    request_id=request_id, correlation_id=correlation_id,
                )
                raise
            started = time.perf_counter()
            try:
                async with self._concurrency:
                    await self._wait_for_request_slot()
                    response = await self._client.get(
                        f"{AMAP_ROUTING_BASE_URL}{AMAP_ROUTING_PATH}",
                        params={**params, "key": self._key.get_secret_value()},
                    )
                provider_request_id = response.headers.get("X-Request-ID") or response.headers.get("X-Request-Id")
                error = self._http_error(response.status_code, attempt, started, provider_request_id)
                if error is not None:
                    self._record(
                        status="failed", attempt=attempt, started=started, error_code=error.code,
                        request_id=request_id, correlation_id=correlation_id,
                        http_status=response.status_code, provider_request_id=provider_request_id,
                    )
                    if error.retryable and attempt <= self._max_retries:
                        await self._backoff(attempt)
                        continue
                    raise error
                try:
                    payload = response.json()
                except ValueError as error:
                    provider_error = self._error(
                        ErrorCode.INVALID_PROVIDER_RESPONSE,
                        "AMap returned a non-JSON response.",
                        attempt=attempt,
                        started=started,
                        provider_request_id=provider_request_id,
                    )
                    self._record(
                        status="failed", attempt=attempt, started=started,
                        error_code=provider_error.code, request_id=request_id,
                        correlation_id=correlation_id, http_status=response.status_code,
                        provider_request_id=provider_request_id,
                    )
                    raise provider_error from error
                if not isinstance(payload, dict):
                    provider_error = self._error(
                        ErrorCode.INVALID_PROVIDER_RESPONSE,
                        "AMap returned an invalid response object.",
                        attempt=attempt,
                        started=started,
                        provider_request_id=provider_request_id,
                    )
                    self._record(
                        status="failed", attempt=attempt, started=started,
                        error_code=provider_error.code, request_id=request_id,
                        correlation_id=correlation_id, http_status=response.status_code,
                        provider_request_id=provider_request_id,
                    )
                    raise provider_error
                provider_error = self._payload_error(payload, attempt, started, provider_request_id)
                if provider_error is not None:
                    self._record(
                        status="failed", attempt=attempt, started=started,
                        error_code=provider_error.code, request_id=request_id,
                        correlation_id=correlation_id, http_status=response.status_code,
                        provider_request_id=provider_request_id,
                        provider_error_code=str(payload.get("infocode", "unknown")),
                    )
                    if provider_error.retryable and attempt <= self._max_retries:
                        await self._backoff(attempt)
                        continue
                    raise provider_error
                self._record(
                    status="succeeded", attempt=attempt, started=started, error_code=None,
                    request_id=request_id, correlation_id=correlation_id,
                    http_status=response.status_code, provider_request_id=provider_request_id,
                    provider_error_code="10000",
                )
                return payload, provider_request_id
            except httpx.TimeoutException as error:
                self._record(
                    status="failed", attempt=attempt, started=started,
                    error_code=ErrorCode.PROVIDER_TIMEOUT, request_id=request_id,
                    correlation_id=correlation_id, provider_error_code="timeout",
                )
                if attempt <= self._max_retries:
                    await self._backoff(attempt)
                    continue
                raise self._error(
                    ErrorCode.PROVIDER_TIMEOUT,
                    "AMap walking route request timed out.",
                    attempt=attempt,
                    started=started,
                ) from error
            except httpx.TransportError as error:
                self._record(
                    status="failed", attempt=attempt, started=started,
                    error_code=ErrorCode.PROVIDER_UNAVAILABLE, request_id=request_id,
                    correlation_id=correlation_id, provider_error_code="transport_error",
                )
                if attempt <= self._max_retries:
                    await self._backoff(attempt)
                    continue
                raise self._error(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "AMap walking route service could not be reached.",
                    attempt=attempt,
                    started=started,
                    retryable=True,
                ) from error
        raise AssertionError("bounded route retry loop exited without a result or error")

    async def _wait_for_request_slot(self) -> None:
        """Space all route HTTP attempts to stay below the configured QPS ceiling."""
        async with self._request_start_lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            delay = self._next_request_start - now
            if delay > 0:
                await asyncio.sleep(delay)
                now = loop.time()
            self._next_request_start = now + self._min_request_interval

    @staticmethod
    def _http_error(status_code: int, attempt: int, started: float, request_id: str | None) -> ProviderError | None:
        if status_code == 429:
            return AmapWalkingRoutingProvider._error(
                ErrorCode.RATE_LIMITED, "AMap rejected the route request due to rate limiting.",
                status_code=429, retryable=True, attempt=attempt, started=started,
                provider_request_id=request_id,
            )
        if status_code in {401, 403}:
            return AmapWalkingRoutingProvider._error(
                ErrorCode.AUTHENTICATION_FAILED, "AMap rejected the configured service credentials.",
                status_code=502, attempt=attempt, started=started, provider_request_id=request_id,
            )
        if status_code >= 500:
            return AmapWalkingRoutingProvider._error(
                ErrorCode.PROVIDER_UNAVAILABLE, "AMap returned a temporary server error.",
                status_code=503, retryable=True, attempt=attempt, started=started,
                provider_request_id=request_id,
            )
        if status_code >= 400:
            return AmapWalkingRoutingProvider._error(
                ErrorCode.INVALID_REQUEST, "AMap rejected the walking route request.",
                status_code=422, attempt=attempt, started=started, provider_request_id=request_id,
            )
        return None

    @classmethod
    def _payload_error(
        cls,
        payload: dict[str, Any],
        attempt: int,
        started: float,
        request_id: str | None,
    ) -> ProviderError | None:
        status = str(payload.get("status", ""))
        infocode = str(payload.get("infocode", ""))
        if status == "1" and infocode == "10000":
            return None
        errors = {
            "10001": (ErrorCode.AUTHENTICATION_FAILED, "AMap rejected the configured service credentials.", 502, False),
            "10003": (ErrorCode.RATE_LIMITED, "AMap daily quota is exhausted.", 429, False),
            "10004": (ErrorCode.RATE_LIMITED, "AMap request frequency limit was reached.", 429, True),
            "10010": (ErrorCode.RATE_LIMITED, "AMap IP quota is exhausted.", 429, False),
            "10014": (ErrorCode.RATE_LIMITED, "AMap service request limit was reached.", 429, True),
            "10015": (ErrorCode.RATE_LIMITED, "AMap instance request limit was reached.", 429, True),
            "10016": (ErrorCode.PROVIDER_UNAVAILABLE, "AMap is busy; retry later.", 503, True),
            "10019": (ErrorCode.RATE_LIMITED, "AMap service quota is exhausted.", 429, False),
            "10020": (ErrorCode.RATE_LIMITED, "AMap key service quota is exhausted.", 429, False),
            "10021": (ErrorCode.RATE_LIMITED, "AMap account service quota is exhausted.", 429, False),
            "10029": (ErrorCode.RATE_LIMITED, "AMap key request quota is exhausted.", 429, False),
            "10044": (ErrorCode.RATE_LIMITED, "AMap account daily quota is exhausted.", 429, False),
            "20000": (ErrorCode.INVALID_REQUEST, "AMap rejected one or more request parameters.", 422, False),
            "20001": (ErrorCode.INVALID_REQUEST, "AMap reports a required request parameter is missing.", 422, False),
            "20002": (ErrorCode.INVALID_REQUEST, "AMap rejected the request protocol.", 422, False),
        }
        code, message, status_code, retryable = errors.get(
            infocode,
            (ErrorCode.PROVIDER_UNAVAILABLE, "AMap returned an unsuccessful route response.", 503, False),
        )
        return cls._error(
            code, message, status_code=status_code, retryable=retryable,
            attempt=attempt, started=started, provider_request_id=request_id,
        )

    @classmethod
    def _parse_response(
        cls,
        payload: dict[str, Any],
        *,
        origin: Coordinates,
        destination: Coordinates,
        provider_request_id: str | None,
        is_mock: bool,
    ) -> RouteResponse:
        route = payload.get("route")
        paths = route.get("paths") if isinstance(route, dict) else None
        if not isinstance(paths, list):
            raise cls._invalid_response("AMap route response is missing the paths list.", provider_request_id)
        if not paths:
            raise cls._error(
                ErrorCode.ROUTE_NOT_FOUND,
                "AMap found no walking route for these coordinates.",
                status_code=404,
                provider_request_id=provider_request_id,
            )
        path = paths[0]
        if not isinstance(path, dict):
            raise cls._invalid_response("AMap returned an invalid walking path.", provider_request_id)
        distance = cls._number(path.get("distance"), "route distance", provider_request_id)
        duration = cls._number(path.get("duration"), "route duration", provider_request_id)
        raw_steps = path.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise cls._error(
                ErrorCode.ROUTE_NOT_FOUND,
                "AMap returned an empty walking route.",
                status_code=404,
                provider_request_id=provider_request_id,
            )

        segments: list[RouteStep] = []
        complete_geometry = True
        geometry: list[Coordinates] = []
        for index, raw_step in enumerate(raw_steps, start=1):
            if not isinstance(raw_step, dict):
                raise cls._invalid_response("AMap returned an invalid walking step.", provider_request_id)
            instruction = raw_step.get("instruction")
            if not isinstance(instruction, str) or not instruction.strip():
                raise cls._invalid_response("AMap walking step is missing its instruction.", provider_request_id)
            step_distance = cls._number(raw_step.get("distance"), "step distance", provider_request_id)
            step_duration = cls._number(raw_step.get("duration"), "step duration", provider_request_id)
            raw_polyline = raw_step.get("polyline")
            step_geometry = None
            if raw_polyline is not None and not isinstance(raw_polyline, str):
                raise cls._invalid_response("AMap walking step geometry has an invalid data type.", provider_request_id)
            if isinstance(raw_polyline, str) and raw_polyline.strip():
                step_geometry = cls._parse_polyline(raw_polyline, provider_request_id)
                if len(step_geometry) < 2:
                    raise cls._invalid_response("AMap walking step geometry requires at least two points.", provider_request_id)
            else:
                complete_geometry = False
            segments.append(RouteStep(
                sequence_number=index,
                instruction=instruction.strip(),
                road=cls._optional_text(raw_step.get("road")),
                orientation=cls._optional_text(raw_step.get("orientation")),
                distance_m=step_distance,
                duration_s=step_duration,
                geometry=step_geometry,
            ))
            if step_geometry:
                for point in step_geometry:
                    if not geometry or point != geometry[-1]:
                        geometry.append(point)

        geometry_available = complete_geometry and len(geometry) >= 2
        warnings = [] if geometry_available else ["route_geometry_unavailable"]
        return RouteResponse(
            origin=origin,
            destination=destination,
            travel_mode="walking",
            distance_m=distance,
            duration_s=duration,
            geometry=geometry if geometry_available else None,
            geometry_status="available" if geometry_available else "unavailable",
            segments=segments,
            provider_name=AMAP_ROUTING_PROVIDER_NAME,
            route_status="available",
            warnings=warnings,
            is_mock=is_mock,
            provider_request_id=provider_request_id,
        )

    @classmethod
    def _parse_polyline(cls, raw_polyline: str, request_id: str | None) -> list[Coordinates]:
        points: list[Coordinates] = []
        try:
            for pair in raw_polyline.split(";"):
                parts = [value.strip() for value in pair.split(",")]
                if len(parts) != 2:
                    raise ValueError("coordinate pair must contain longitude and latitude")
                longitude, latitude = (float(value) for value in parts)
                if not math.isfinite(longitude) or not math.isfinite(latitude):
                    raise ValueError("coordinate values must be finite")
                points.append(Coordinates(
                    longitude=longitude,
                    latitude=latitude,
                    coordinate_system=CoordinateSystem.GCJ02.value,
                ))
        except (TypeError, ValueError, ValidationError) as error:
            raise cls._invalid_response("AMap walking route contains invalid geometry coordinates.", request_id) from error
        if len(points) < 2:
            raise cls._invalid_response("AMap walking route geometry contains too few coordinates.", request_id)
        return points

    @staticmethod
    def _number(value: Any, label: str, request_id: str | None) -> float:
        try:
            if isinstance(value, bool):
                raise ValueError("boolean is not a numeric route value")
            number = float(value)
            if not math.isfinite(number) or number < 0:
                raise ValueError("route values must be finite and non-negative")
            return number
        except (TypeError, ValueError, OverflowError) as error:
            raise AmapWalkingRoutingProvider._invalid_response(
                f"AMap walking route is missing a valid {label}.", request_id,
            ) from error

    @staticmethod
    def _optional_text(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        value = value.strip()
        return value or None

    @classmethod
    def _invalid_response(cls, message: str, request_id: str | None) -> ProviderError:
        return cls._error(
            ErrorCode.INVALID_PROVIDER_RESPONSE,
            message,
            status_code=502,
            provider_request_id=request_id,
        )

    @classmethod
    def _error(
        cls,
        code: ErrorCode,
        message: str,
        *,
        status_code: int = 503,
        retryable: bool = False,
        attempt: int = 1,
        started: float | None = None,
        provider_request_id: str | None = None,
    ) -> ProviderError:
        return ProviderError(
            cls.name,
            code,
            message,
            status_code=status_code,
            retryable=retryable,
            attempt_count=attempt,
            elapsed_ms=(time.perf_counter() - started) * 1000 if started is not None else None,
            provider_request_id=provider_request_id,
        )

    def _record(
        self,
        *,
        status: str,
        attempt: int,
        started: float | None,
        error_code: ErrorCode | None,
        request_id: str | None,
        correlation_id: str | None,
        http_status: int | None = None,
        provider_request_id: str | None = None,
        provider_error_code: str | None = None,
    ) -> None:
        duration_ms = max(0, (time.perf_counter() - started) * 1000) if started is not None else 0
        record = ProviderCallRecord(
            provider_name=self.name,
            operation="walking_route",
            status=status,
            duration_ms=duration_ms,
            attempt=attempt,
            http_status=http_status,
            provider_error_code=provider_error_code or (error_code.value if error_code else None),
            provider_request_id=provider_request_id,
            request_id=request_id,
            correlation_id=correlation_id,
            is_mock=self._is_mock,
        )
        self._usage.record(record)
        logger.info(
            "amap_walking_route_%s" % status,
            extra={
                "correlation_id": correlation_id,
                "request_id": request_id,
                "provider_name": self.name,
                "attempt": attempt,
                "duration_ms": duration_ms,
                "http_status": http_status,
                "provider_error_code": record.provider_error_code,
            },
        )

    @staticmethod
    async def _backoff(attempt: int) -> None:
        await asyncio.sleep(min(0.2 * (2 ** (attempt - 1)), 2))

    async def aclose(self) -> None:
        """Close an adapter-owned asynchronous HTTP client."""
        if self._owns_client:
            await self._client.aclose()
