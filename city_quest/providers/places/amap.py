"""AMap Web Service Search POI adapter using the documented v3 endpoints."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections import deque
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Literal

import httpx
from pydantic import SecretStr, ValidationError

from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.providers.contracts import (
    Coordinates,
    NearbyPlacesRequest,
    NearbyPlacesResponse,
    PlaceDetailsRequest,
    PlaceDetailsResponse,
    PlaceResult,
    PlaceSearchRequest,
    ProviderCallRecord,
)

AMAP_PROVIDER_NAME = "amap_web_service"
AMAP_SEARCH_DOCUMENTATION = "https://lbs.amap.com/api/webservice/guide/api-advanced/search"
AMAP_COORDINATE_DOCUMENTATION = "https://lbs.amap.com/api/webservice/guide/api/convert"
AMAP_ERROR_DOCUMENTATION = "https://lbs.amap.com/api/webservice/guide/tools/info"
AMAP_BASE_URL = "https://restapi.amap.com"
httpx_logger = logging.getLogger("httpx")


class AmapHttpLogRedactionFilter(logging.Filter):
    """Hide request URL query strings that can contain keys or exact positions."""

    _URL_QUERY = re.compile(r"(?i)(https?://[^\s?]+)\?[^\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "httpx":
            record.msg = self._URL_QUERY.sub(r"\1?[REDACTED]", record.getMessage())
            record.args = ()
        return True


def install_amap_http_log_redaction() -> None:
    """Install one filter because HTTPX logs complete request URLs at INFO."""
    if not any(isinstance(item, AmapHttpLogRedactionFilter) for item in httpx_logger.filters):
        httpx_logger.addFilter(AmapHttpLogRedactionFilter())


class AmapUsageTracker:
    """Enforce local per-instance call budgets and retain sanitized attempt records."""

    def __init__(self, max_calls_per_minute: int, max_calls_per_day: int) -> None:
        self.max_calls_per_minute = max_calls_per_minute
        self.max_calls_per_day = max_calls_per_day
        self._minute_calls: deque[float] = deque()
        self._utc_day: str | None = None
        self._day_calls = 0
        self._records: list[ProviderCallRecord] = []
        self._lock = Lock()

    def claim_attempt(self) -> None:
        """Consume one HTTP attempt under configurable local safety budgets."""
        now = time.monotonic()
        utc_day = datetime.now(timezone.utc).date().isoformat()
        with self._lock:
            while self._minute_calls and now - self._minute_calls[0] >= 60:
                self._minute_calls.popleft()
            if self._utc_day != utc_day:
                self._utc_day = utc_day
                self._day_calls = 0
            if len(self._minute_calls) >= self.max_calls_per_minute:
                raise ProviderError(
                    AMAP_PROVIDER_NAME,
                    ErrorCode.RATE_LIMITED,
                    "The configured local AMap per-minute call budget is exhausted.",
                    status_code=429,
                    retryable=True,
                )
            if self._day_calls >= self.max_calls_per_day:
                raise ProviderError(
                    AMAP_PROVIDER_NAME,
                    ErrorCode.RATE_LIMITED,
                    "The configured local AMap daily call budget is exhausted.",
                    status_code=429,
                    retryable=False,
                )
            self._minute_calls.append(now)
            self._day_calls += 1

    def record(self, value: ProviderCallRecord) -> None:
        """Retain bounded metadata for successful/failed outbound attempts."""
        with self._lock:
            self._records.append(value)
            if len(self._records) > 1_000:
                del self._records[: len(self._records) - 1_000]

    @property
    def records(self) -> list[ProviderCallRecord]:
        with self._lock:
            return list(self._records)

    @property
    def total_calls_today(self) -> int:
        with self._lock:
            return self._day_calls


class AmapPlacesProvider:
    """Keyword, nearby, and ID detail calls with validated AMap normalization.

    API contract verified against AMap Search POI documentation retrieved on
    2026-12-15. Web Service coordinates are sent/returned as GCJ-02. This
    adapter normalizes each returned POI to GCJ-02 and leaves canonical WGS84
    conversion to the Place Service.
    """

    name = AMAP_PROVIDER_NAME
    keyword_path = "/v3/place/text"
    nearby_path = "/v3/place/around"
    details_path = "/v3/place/detail"

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        usage_tracker: AmapUsageTracker | None = None,
        coordinate_transformer: CoordinateTransformer | None = None,
    ) -> None:
        self._key: SecretStr | None = settings.amap_web_service_key
        install_amap_http_log_redaction()
        self._client = client or httpx.AsyncClient(
            base_url=AMAP_BASE_URL,
            timeout=httpx.Timeout(settings.amap_timeout_seconds),
            follow_redirects=False,
        )
        self._owns_client = client is None
        self._max_retries = settings.amap_max_retries
        self._usage = usage_tracker or AmapUsageTracker(
            settings.amap_max_calls_per_minute,
            settings.amap_max_calls_per_day,
        )
        self._coordinate_transformer = coordinate_transformer or CoordinateTransformer()
        self._concurrency = asyncio.Semaphore(settings.amap_max_concurrent_requests)

    @property
    def call_records(self) -> list[ProviderCallRecord]:
        """Return sanitized quota and latency history without query/coordinate/key values."""
        return self._usage.records

    @property
    def total_calls_today(self) -> int:
        """Return this process-local configured budget usage, not AMap console quota."""
        return self._usage.total_calls_today

    async def search_places(
        self,
        request: PlaceSearchRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> NearbyPlacesResponse:
        """Search AMap `/v3/place/text` with bounded page size and Changsha scope."""
        params: dict[str, Any] = {
            "keywords": request.keywords,
            "city": request.city,
            "citylimit": "true" if request.city_limit else "false",
            "offset": request.limit,
            "page": request.page,
            "extensions": "all",
            "output": "JSON",
        }
        if request.categories:
            params["types"] = "|".join(request.categories)
        return await self._search(
            path=self.keyword_path,
            params=params,
            operation="keyword_search",
            request_id=request_id,
            correlation_id=correlation_id,
        )

    async def search_nearby(
        self,
        request: NearbyPlacesRequest,
        *,
        keywords: str | None = None,
        city: str | None = None,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> NearbyPlacesResponse:
        """Search AMap `/v3/place/around` after explicit conversion to GCJ-02."""
        point = GeoPoint(
            longitude=request.center.longitude,
            latitude=request.center.latitude,
            coordinate_system=CoordinateSystem(request.center.coordinate_system),
        )
        amap_point = self._coordinate_transformer.convert(point, CoordinateSystem.GCJ02)
        params: dict[str, Any] = {
            "location": f"{amap_point.longitude:.6f},{amap_point.latitude:.6f}",
            "radius": request.radius_m,
            "offset": min(request.limit, 25),
            "page": 1,
            "sortrule": "distance",
            "extensions": "all",
            "output": "JSON",
        }
        if keywords:
            params["keywords"] = keywords
        if request.categories:
            params["types"] = "|".join(request.categories)
        if not keywords and not request.categories:
            raise ProviderError(
                self.name,
                ErrorCode.INVALID_REQUEST,
                "Nearby search requires at least one keyword or category.",
                status_code=422,
            )
        if city:
            params["city"] = city
        return await self._search(
            path=self.nearby_path,
            params=params,
            operation="nearby_search",
            request_id=request_id,
            correlation_id=correlation_id,
        )

    async def get_place_details(
        self,
        request: PlaceDetailsRequest,
        *,
        request_id: str | None = None,
        correlation_id: str | None = None,
    ) -> PlaceDetailsResponse:
        """Resolve one AMap POI ID through the documented ID detail endpoint."""
        payload = await self._request_json(
            path=self.details_path,
            params={"id": request.provider_place_id},
            operation="place_details",
            request_id=request_id,
            correlation_id=correlation_id,
        )
        pois = payload.get("pois")
        if not isinstance(pois, list) or not pois:
            raise ProviderError(
                self.name,
                ErrorCode.NO_RESULTS,
                "AMap returned no detail for this provider place ID.",
                status_code=404,
            )
        place, warnings = self._parse_poi(pois[0])
        if place is None:
            raise ProviderError(
                self.name,
                ErrorCode.INVALID_PROVIDER_RESPONSE,
                "AMap returned a place detail without a usable name.",
                status_code=502,
            )
        return PlaceDetailsResponse(
            place=place,
            provider_name=self.name,
            warnings=warnings,
            is_mock=False,
        )

    async def _search(
        self,
        *,
        path: str,
        params: dict[str, Any],
        operation: Literal["keyword_search", "nearby_search"],
        request_id: str | None,
        correlation_id: str | None,
    ) -> NearbyPlacesResponse:
        payload = await self._request_json(
            path=path,
            params=params,
            operation=operation,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        raw_pois = payload.get("pois", [])
        if not isinstance(raw_pois, list):
            raise ProviderError(
                self.name,
                ErrorCode.INVALID_PROVIDER_RESPONSE,
                "AMap POI search response contained an invalid 'pois' field.",
                status_code=502,
            )
        places: list[PlaceResult] = []
        warnings: list[str] = []
        for raw_poi in raw_pois:
            place, item_warnings = self._parse_poi(raw_poi)
            warnings.extend(item_warnings)
            if place is not None:
                places.append(place)
        if not places:
            warnings.append("AMap search returned no usable places.")
        return NearbyPlacesResponse(
            places=places,
            provider_name=self.name,
            warnings=list(dict.fromkeys(warnings)),
            source_type="provider",
            is_mock=False,
        )

    async def _request_json(
        self,
        *,
        path: str,
        params: dict[str, Any],
        operation: Literal["keyword_search", "nearby_search", "place_details"],
        request_id: str | None,
        correlation_id: str | None,
    ) -> dict[str, Any]:
        if self._key is None or not self._key.get_secret_value():
            self._record_failure(operation, 1, ErrorCode.PROVIDER_NOT_CONFIGURED, request_id, correlation_id)
            raise ProviderError(
                self.name,
                ErrorCode.PROVIDER_NOT_CONFIGURED,
                "CITYQUEST_AMAP_WEB_SERVICE_KEY is not configured.",
                status_code=503,
            )
        for attempt in range(1, self._max_retries + 2):
            try:
                self._usage.claim_attempt()
            except ProviderError as error:
                self._record_failure(operation, attempt, error.code, request_id, correlation_id)
                raise
            started = time.perf_counter()
            try:
                async with self._concurrency:
                    response = await self._client.get(
                        f"{AMAP_BASE_URL}{path}",
                        params={**params, "key": self._key.get_secret_value()},
                    )
                request_reference = response.headers.get("X-Request-ID") or response.headers.get("X-Request-Id")
                if response.status_code == 429:
                    self._record(operation, attempt, started, "failed", 429, "http_429", request_reference, request_id, correlation_id)
                    error = ProviderError(
                        self.name,
                        ErrorCode.RATE_LIMITED,
                        "AMap rejected the request due to HTTP rate limiting.",
                        status_code=429,
                        retryable=True,
                        attempt_count=attempt,
                        elapsed_ms=(time.perf_counter() - started) * 1000,
                        provider_request_id=request_reference,
                    )
                    if attempt <= self._max_retries:
                        await self._backoff(attempt)
                        continue
                    raise error
                if response.status_code >= 500:
                    self._record(operation, attempt, started, "failed", response.status_code, "http_5xx", request_reference, request_id, correlation_id)
                    if attempt <= self._max_retries:
                        await self._backoff(attempt)
                        continue
                    raise ProviderError(
                        self.name,
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        "AMap returned a temporary server error.",
                        status_code=503,
                        retryable=True,
                        attempt_count=attempt,
                        elapsed_ms=(time.perf_counter() - started) * 1000,
                        provider_request_id=request_reference,
                    )
                if response.status_code >= 400:
                    self._record(operation, attempt, started, "failed", response.status_code, "http_error", request_reference, request_id, correlation_id)
                    raise ProviderError(
                        self.name,
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        "AMap rejected the request.",
                        status_code=502,
                        attempt_count=attempt,
                        elapsed_ms=(time.perf_counter() - started) * 1000,
                        provider_request_id=request_reference,
                    )
                try:
                    payload = response.json()
                except ValueError as error:
                    self._record(operation, attempt, started, "failed", response.status_code, "invalid_json", request_reference, request_id, correlation_id)
                    raise ProviderError(
                        self.name,
                        ErrorCode.INVALID_PROVIDER_RESPONSE,
                        "AMap returned a non-JSON response.",
                        status_code=502,
                        attempt_count=attempt,
                        elapsed_ms=(time.perf_counter() - started) * 1000,
                        provider_request_id=request_reference,
                    ) from error
                if not isinstance(payload, dict):
                    self._record(operation, attempt, started, "failed", response.status_code, "invalid_json_shape", request_reference, request_id, correlation_id)
                    raise ProviderError(
                        self.name,
                        ErrorCode.INVALID_PROVIDER_RESPONSE,
                        "AMap returned a response with an invalid JSON shape.",
                        status_code=502,
                    )
                error = self._provider_payload_error(payload, attempt, started, request_reference)
                if error:
                    self._record(operation, attempt, started, "failed", response.status_code, str(payload.get("infocode")), request_reference, request_id, correlation_id)
                    if error.retryable and attempt <= self._max_retries:
                        await self._backoff(attempt)
                        continue
                    raise error
                self._record(operation, attempt, started, "succeeded", response.status_code, "10000", request_reference, request_id, correlation_id)
                return payload
            except httpx.TimeoutException as error:
                self._record(operation, attempt, started, "failed", None, "timeout", None, request_id, correlation_id)
                if attempt <= self._max_retries:
                    await self._backoff(attempt)
                    continue
                raise ProviderError(
                    self.name,
                    ErrorCode.PROVIDER_TIMEOUT,
                    "AMap request timed out.",
                    status_code=504,
                    retryable=True,
                    attempt_count=attempt,
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                ) from error
            except httpx.TransportError as error:
                self._record(operation, attempt, started, "failed", None, "transport_error", None, request_id, correlation_id)
                if attempt <= self._max_retries:
                    await self._backoff(attempt)
                    continue
                raise ProviderError(
                    self.name,
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "AMap transport is unavailable.",
                    status_code=503,
                    retryable=True,
                    attempt_count=attempt,
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                ) from error
        raise AssertionError("bounded AMap retry loop exited without a result or provider error")

    @staticmethod
    def _provider_payload_error(
        payload: dict[str, Any],
        attempt: int,
        started: float,
        request_reference: str | None,
    ) -> ProviderError | None:
        status = str(payload.get("status", ""))
        infocode = str(payload.get("infocode", ""))
        if status == "1" and infocode == "10000":
            return None
        details: dict[str, tuple[ErrorCode, str, int, bool]] = {
            "10001": (ErrorCode.AUTHENTICATION_FAILED, "AMap rejected its configured service credentials.", 502, False),
            "10003": (ErrorCode.RATE_LIMITED, "AMap daily quota is exhausted.", 429, False),
            "10004": (ErrorCode.RATE_LIMITED, "AMap request frequency limit was reached.", 429, True),
            "10010": (ErrorCode.RATE_LIMITED, "AMap IP quota is exhausted.", 429, False),
            "10014": (ErrorCode.RATE_LIMITED, "AMap service request limit was reached.", 429, True),
            "10015": (ErrorCode.RATE_LIMITED, "AMap instance request limit was reached.", 429, True),
            "10016": (ErrorCode.PROVIDER_UNAVAILABLE, "AMap is busy; retry later.", 503, True),
            "10019": (ErrorCode.RATE_LIMITED, "AMap service quota is exhausted.", 429, True),
            "10020": (ErrorCode.RATE_LIMITED, "AMap key service quota is exhausted.", 429, True),
            "10021": (ErrorCode.RATE_LIMITED, "AMap account service quota is exhausted.", 429, True),
            "10029": (ErrorCode.RATE_LIMITED, "AMap key request quota is exhausted.", 429, False),
            "10044": (ErrorCode.RATE_LIMITED, "AMap account daily quota is exhausted.", 429, False),
            "20000": (ErrorCode.INVALID_REQUEST, "AMap rejected one or more request parameters.", 422, False),
            "20001": (ErrorCode.INVALID_REQUEST, "AMap reports a required request parameter is missing.", 422, False),
            "20002": (ErrorCode.INVALID_REQUEST, "AMap rejected the request protocol.", 422, False),
        }
        code, message, http_status, retryable = details.get(
            infocode,
            (ErrorCode.PROVIDER_UNAVAILABLE, "AMap returned an unsuccessful provider response.", 503, False),
        )
        return ProviderError(
            AMAP_PROVIDER_NAME,
            code,
            message,
            status_code=http_status,
            retryable=retryable,
            attempt_count=attempt,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            provider_request_id=request_reference,
        )

    @staticmethod
    def _parse_poi(raw: Any) -> tuple[PlaceResult | None, list[str]]:
        if not isinstance(raw, dict):
            return None, ["A POI item was discarded because it was not an object."]
        name = raw.get("name")
        provider_id = raw.get("id")
        if not isinstance(name, str) or not name.strip():
            return None, ["A POI item was discarded because its name was empty."]
        warnings: list[str] = []
        point = None
        location = raw.get("location")
        if isinstance(location, str):
            pieces = location.split(",")
            if len(pieces) == 2:
                try:
                    longitude, latitude = (float(part) for part in pieces)
                    if math.isfinite(longitude) and math.isfinite(latitude):
                        point = Coordinates(
                            longitude=longitude,
                            latitude=latitude,
                            coordinate_system="GCJ02",
                        )
                except (ValueError, ValidationError):
                    point = None
        if point is None:
            warnings.append(f"POI '{name.strip()}' has no usable AMap GCJ-02 location and is not navigable.")
        def optional_text(field: str) -> str | None:
            value = raw.get(field)
            return value.strip() if isinstance(value, str) and value.strip() else None
        return PlaceResult(
            provider_place_id=provider_id if isinstance(provider_id, str) and provider_id else None,
            name=name,
            address=optional_text("address"),
            category=optional_text("type"),
            typecode=optional_text("typecode"),
            city_name=optional_text("cityname"),
            district_name=optional_text("adname"),
            phone=optional_text("tel"),
            coordinates=point,
            source_name=AMAP_PROVIDER_NAME,
            source_url=AMAP_SEARCH_DOCUMENTATION,
            verification_status="partially_verified",
            source_type="provider",
            is_mock=False,
        ), warnings

    def _record_failure(
        self,
        operation: Literal["keyword_search", "nearby_search", "place_details"],
        attempt: int,
        error_code: ErrorCode,
        request_id: str | None,
        correlation_id: str | None,
    ) -> None:
        self._usage.record(ProviderCallRecord(
            provider_name=self.name,
            operation=operation,
            status="failed",
            duration_ms=0,
            attempt=attempt,
            provider_error_code=error_code.value,
            request_id=request_id,
            correlation_id=correlation_id,
        ))

    def _record(
        self,
        operation: Literal["keyword_search", "nearby_search", "place_details"],
        attempt: int,
        started: float,
        status: Literal["succeeded", "failed"],
        http_status: int | None,
        provider_error_code: str | None,
        provider_request_id: str | None,
        request_id: str | None,
        correlation_id: str | None,
    ) -> None:
        self._usage.record(ProviderCallRecord(
            provider_name=self.name,
            operation=operation,
            status=status,
            duration_ms=max(0, (time.perf_counter() - started) * 1000),
            attempt=attempt,
            http_status=http_status,
            provider_error_code=provider_error_code,
            provider_request_id=provider_request_id,
            request_id=request_id,
            correlation_id=correlation_id,
        ))

    @staticmethod
    async def _backoff(attempt: int) -> None:
        await asyncio.sleep(min(0.2 * (2 ** (attempt - 1)), 2))

    async def aclose(self) -> None:
        """Close the owned HTTP connection pool."""
        if self._owns_client:
            await self._client.aclose()
