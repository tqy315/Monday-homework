"""AMap walking-route request, errors, geometry, retries, and E1 mapping tests."""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
from pydantic import ValidationError

from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.db.models.itinerary import RouteSegment
from city_quest.domain.coordinates import CoordinateSystem, CoordinateTransformer, GeoPoint
from city_quest.providers.contracts import Coordinates, RouteRequest, RouteResponse
from city_quest.providers.places.amap import AmapUsageTracker
from city_quest.providers.routing.amap import AmapWalkingRoutingProvider
from city_quest.providers.routing.base import UnconfiguredRoutingProvider, build_routing_provider


def _settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "app_env": "test",
        "routing_provider": "amap",
        "amap_web_service_key": "test-only-route-key",
        "amap_max_retries": 0,
        "amap_min_request_interval_seconds": 0,
        **overrides,
    }
    return Settings(**values)


def _request(
    origin: tuple[float, float] = (112.9388, 28.2282),
    destination: tuple[float, float] = (112.9412, 28.2291),
    coordinate_system: str = "WGS84",
) -> RouteRequest:
    return RouteRequest(
        origin=Coordinates(longitude=origin[0], latitude=origin[1], coordinate_system=coordinate_system),
        destination=Coordinates(longitude=destination[0], latitude=destination[1], coordinate_system=coordinate_system),
        travel_mode="walking",
    )


def _step(polyline: str | None, *, distance="40.5", duration="60") -> dict:
    result = {
        "instruction": "向东步行 40 米",
        "road": "演示道路",
        "orientation": "东",
        "distance": distance,
        "duration": duration,
    }
    if polyline is not None:
        result["polyline"] = polyline
    return result


def _payload(
    *,
    status="1",
    infocode="10000",
    paths: list[dict] | None = None,
) -> dict:
    return {
        "status": status,
        "info": "OK" if status == "1" else "invalid request detail",
        "infocode": infocode,
        "route": {
            "origin": "112.944000,28.231000",
            "destination": "112.946000,28.232000",
            "paths": paths if paths is not None else [{
                "distance": "88",
                "duration": "125.5",
                "steps": [
                    _step("112.944000,28.231000;112.944500,28.231100"),
                    _step("112.944500,28.231100;112.945000,28.231500;112.946000,28.232000", distance="47.5", duration="65.5"),
                ],
            }],
        },
    }


def _provider(handler, *, settings=None, tracker=None):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return client, AmapWalkingRoutingProvider(
        settings or _settings(), client=client, usage_tracker=tracker, is_mock=True,
    )


def test_mock_amap_route_parses_totals_ordered_steps_and_provider_polylines() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_payload(), headers={"X-Request-ID": "route-request-7"})

    client, provider = _provider(handler)
    try:
        result = asyncio.run(provider.calculate_route(
            _request(), request_id="request-7", correlation_id="corr-7",
        ))
    finally:
        asyncio.run(client.aclose())

    assert len(requests) == 1
    request = requests[0]
    params = dict(request.url.params)
    expected_origin = CoordinateTransformer().convert(
        GeoPoint(longitude=112.9388, latitude=28.2282, coordinate_system="WGS84"),
        CoordinateSystem.GCJ02,
    )
    assert request.method == "GET"
    assert request.url.host == "restapi.amap.com"
    assert request.url.path == "/v3/direction/walking"
    assert params["origin"] == f"{expected_origin.longitude:.6f},{expected_origin.latitude:.6f}"
    assert params["extensions"] == "all"
    assert params["output"] == "JSON"
    assert params["key"] == "test-only-route-key"
    assert result.route_status == "available"
    assert result.distance_m == 88
    assert result.duration_s == 125.5
    assert result.travel_mode == "walking"
    assert result.geometry_status == "available"
    assert len(result.segments) == 2
    assert [segment.sequence_number for segment in result.segments] == [1, 2]
    assert result.segments[1].distance_m == 47.5
    assert len(result.geometry) == 4  # duplicate boundary point is merged
    assert all(point.coordinate_system == "GCJ02" for point in result.geometry)
    assert result.provider_request_id == "route-request-7"
    assert result.is_mock is True
    assert provider.call_records[0].is_mock is True
    assert provider.call_records[0].operation == "walking_route"
    assert provider.call_records[0].correlation_id == "corr-7"


@pytest.mark.parametrize(
    ("system", "origin", "destination"),
    [
        ("WGS84", (112.9388, 28.2282), (112.9412, 28.2291)),
        ("GCJ02", (112.9440, 28.2310), (112.9460, 28.2320)),
        ("BD09", (112.9502, 28.2370), (112.9522, 28.2380)),
    ],
)
def test_all_supported_input_coordinate_systems_are_sent_as_gcj02(system, origin, destination) -> None:
    requests: list[httpx.Request] = []
    client, provider = _provider(lambda request: (requests.append(request) or httpx.Response(200, json=_payload())))
    try:
        result = asyncio.run(provider.calculate_route(_request(origin, destination, system)))
    finally:
        asyncio.run(client.aclose())
    params = dict(requests[0].url.params)
    expected = CoordinateTransformer().convert(
        GeoPoint(longitude=origin[0], latitude=origin[1], coordinate_system=system),
        CoordinateSystem.GCJ02,
    )
    assert params["origin"] == f"{expected.longitude:.6f},{expected.latitude:.6f}"
    assert result.origin.coordinate_system == "GCJ02"
    assert result.destination.coordinate_system == "GCJ02"


def test_invalid_coordinates_and_unsupported_travel_mode_fail_before_http() -> None:
    with pytest.raises(ValidationError):
        Coordinates(longitude=181, latitude=28, coordinate_system="WGS84")

    requests: list[httpx.Request] = []
    client, provider = _provider(lambda request: (requests.append(request) or httpx.Response(200, json=_payload())))
    try:
        with pytest.raises(ProviderError) as invalid_mode:
            asyncio.run(provider.calculate_route(_request().model_copy(update={"travel_mode": "cycling"})))
    finally:
        asyncio.run(client.aclose())
    assert invalid_mode.value.code == ErrorCode.INVALID_REQUEST
    assert requests == []


@pytest.mark.parametrize("payload", [[], {"status": "1", "infocode": "10000"}, {"status": "1", "infocode": "10000", "route": {"paths": "bad"}}])
def test_invalid_response_shapes_are_rejected(payload) -> None:
    client, provider = _provider(lambda _request: httpx.Response(200, json=payload))
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == ErrorCode.INVALID_PROVIDER_RESPONSE


def test_empty_path_is_route_not_found() -> None:
    client, provider = _provider(lambda _request: httpx.Response(200, json=_payload(paths=[])))
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == ErrorCode.ROUTE_NOT_FOUND
    assert error.value.status_code == 404


@pytest.mark.parametrize(
    ("http_status", "expected_code", "retryable"),
    [
        (400, ErrorCode.INVALID_REQUEST, False),
        (401, ErrorCode.AUTHENTICATION_FAILED, False),
        (429, ErrorCode.RATE_LIMITED, True),
        (503, ErrorCode.PROVIDER_UNAVAILABLE, True),
    ],
)
def test_http_errors_are_classified_without_logging_response_bodies(http_status, expected_code, retryable) -> None:
    client, provider = _provider(lambda _request: httpx.Response(http_status, text="private response detail"))
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == expected_code
    assert error.value.retryable is retryable
    assert "private response detail" not in str(error.value)
    assert len(provider.call_records) == 1


def test_missing_polyline_keeps_provider_metrics_and_marks_geometry_unavailable() -> None:
    payload = _payload(paths=[{
        "distance": "88", "duration": "125", "steps": [_step(None)],
    }])
    client, provider = _provider(lambda _request: httpx.Response(200, json=payload))
    try:
        route = asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert route.route_status == "available"
    assert route.distance_m == 88
    assert route.duration_s == 125
    assert route.geometry is None
    assert route.geometry_status == "unavailable"
    assert route.segments[0].geometry is None
    assert "route_geometry_unavailable" in route.warnings


def test_malformed_polyline_and_missing_step_metrics_are_invalid_responses() -> None:
    invalid_payloads = [
        _payload(paths=[{"distance": "88", "duration": "125", "steps": [_step("bad-coordinate")] }]),
        _payload(paths=[{"distance": "88", "duration": "125", "steps": [_step("999,28;999.1,28.1")] }]),
        _payload(paths=[{"distance": "88", "duration": "125", "steps": [_step([112.9, 28.2])] }]),
        _payload(paths=[{"distance": "88", "duration": "125", "steps": [{"instruction": "walk", "polyline": "112,28;112.1,28"}]}]),
    ]
    for payload in invalid_payloads:
        client, provider = _provider(lambda _request, result=payload: httpx.Response(200, json=result))
        try:
            with pytest.raises(ProviderError) as error:
                asyncio.run(provider.calculate_route(_request()))
        finally:
            asyncio.run(client.aclose())
        assert error.value.code == ErrorCode.INVALID_PROVIDER_RESPONSE


@pytest.mark.parametrize(
    ("infocode", "expected", "retryable"),
    [
        ("10001", ErrorCode.AUTHENTICATION_FAILED, False),
        ("10003", ErrorCode.RATE_LIMITED, False),
        ("10004", ErrorCode.RATE_LIMITED, True),
        ("20000", ErrorCode.INVALID_REQUEST, False),
        ("10016", ErrorCode.PROVIDER_UNAVAILABLE, True),
    ],
)
def test_amap_error_codes_use_shared_error_contract(infocode, expected, retryable) -> None:
    client, provider = _provider(lambda _request: httpx.Response(
        200, json=_payload(status="0", infocode=infocode, paths=[]),
    ))
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == expected
    assert error.value.retryable is retryable
    assert "invalid request detail" not in str(error.value)
    assert provider.call_records[0].provider_error_code == infocode


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("timeout"), httpx.ConnectError("offline")])
def test_timeout_and_connection_errors_retry_only_within_configured_bound(failure) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise failure
        return httpx.Response(200, json=_payload())

    client, provider = _provider(handler, settings=_settings(amap_max_retries=1))
    try:
        result = asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert result.route_status == "available"
    assert calls == 2
    assert [record.status for record in provider.call_records] == ["failed", "succeeded"]


def test_concurrent_route_requests_are_started_at_configured_spacing() -> None:
    request_times: list[float] = []

    async def run_requests(client, provider):
        await asyncio.gather(*(provider.calculate_route(_request()) for _ in range(4)))

    def handler(_request: httpx.Request) -> httpx.Response:
        request_times.append(asyncio.get_running_loop().time())
        return httpx.Response(200, json=_payload())

    client, provider = _provider(
        handler,
        settings=_settings(amap_min_request_interval_seconds=0.03, amap_max_concurrent_requests=4),
    )
    try:
        asyncio.run(run_requests(client, provider))
    finally:
        asyncio.run(client.aclose())

    assert len(request_times) == 4
    assert all(
        later - earlier >= 0.025
        for earlier, later in zip(request_times, request_times[1:])
    )


def test_invalid_request_code_does_not_retry() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_payload(status="0", infocode="20000", paths=[]))

    client, provider = _provider(handler, settings=_settings(amap_max_retries=2))
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == ErrorCode.INVALID_REQUEST
    assert calls == 1


def test_retryable_provider_error_obeys_configured_retry_limit() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(200, json=_payload(status="0", infocode="10016", paths=[]))
        return httpx.Response(200, json=_payload())

    client, provider = _provider(handler, settings=_settings(amap_max_retries=1))
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert calls == 2
    assert len(provider.call_records) == 2


def test_missing_key_and_local_budget_are_explicit() -> None:
    client, missing_key_provider = _provider(
        lambda _request: httpx.Response(200, json=_payload()),
        settings=_settings(amap_web_service_key=None),
    )
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(missing_key_provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == ErrorCode.PROVIDER_NOT_CONFIGURED
    assert missing_key_provider.call_records[0].provider_error_code == ErrorCode.PROVIDER_NOT_CONFIGURED.value

    tracker = AmapUsageTracker(max_calls_per_minute=1, max_calls_per_day=2)
    calls = 0

    def count_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_payload())

    client, budget_provider = _provider(count_handler, tracker=tracker)
    try:
        asyncio.run(budget_provider.calculate_route(_request()))
        with pytest.raises(ProviderError) as limited:
            asyncio.run(budget_provider.calculate_route(_request()))
    finally:
        asyncio.run(client.aclose())
    assert limited.value.code == ErrorCode.RATE_LIMITED
    assert calls == 1


def test_routing_factory_defaults_to_unconfigured_and_amap_can_start_without_key() -> None:
    unconfigured = build_routing_provider(Settings(_env_file=None, routing_provider="none"))
    assert isinstance(unconfigured, UnconfiguredRoutingProvider)
    provider = build_routing_provider(Settings(_env_file=None, routing_provider="amap"))
    assert isinstance(provider, AmapWalkingRoutingProvider)
    asyncio.run(provider.aclose())


def test_provider_logs_and_call_records_do_not_contain_keys_or_route_parameters(caplog) -> None:
    secret = "secret-route-key-never-log"
    client, provider = _provider(
        lambda _request: httpx.Response(200, json=_payload()),
        settings=_settings(amap_web_service_key=secret),
    )
    try:
        with caplog.at_level(logging.INFO, logger="city_quest.providers.routing.amap"):
            asyncio.run(provider.calculate_route(_request(), request_id="safe-request", correlation_id="safe-correlation"))
    finally:
        asyncio.run(client.aclose())
    emitted = caplog.text + provider.call_records[0].model_dump_json()
    assert secret not in emitted
    assert "112.9388" not in emitted
    assert "safe-correlation" in emitted


def test_provider_response_maps_directly_to_e1_route_segment() -> None:
    route = RouteResponse(
        origin=Coordinates(longitude=112.944, latitude=28.231, coordinate_system="GCJ02"),
        destination=Coordinates(longitude=112.946, latitude=28.232, coordinate_system="GCJ02"),
        travel_mode="walking",
        distance_m=88,
        duration_s=125.5,
        geometry=[
            Coordinates(longitude=112.944, latitude=28.231, coordinate_system="GCJ02"),
            Coordinates(longitude=112.946, latitude=28.232, coordinate_system="GCJ02"),
        ],
        geometry_status="available",
        segments=[],
        provider_name="amap_web_service",
        route_status="available",
        is_mock=True,
    )
    segment = RouteSegment(
        id="segment-1",
        **route.to_route_segment_values(
            itinerary_version_id="version-1",
            sequence_number=1,
            from_stop_id="stop-1",
            to_stop_id="stop-2",
        ),
    )
    assert segment.distance_m == 88
    assert segment.duration_s == 125.5
    assert segment.coordinate_system == "GCJ02"
    assert len(segment.geometry) == 2
    assert segment.is_mock is True
