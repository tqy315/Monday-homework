"""AMap request contracts, normalization, errors, retries, quotas, and records."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from city_quest.core.config import Settings
from city_quest.core.errors import ErrorCode, ProviderError
from city_quest.domain.coordinates import CoordinateSystem, GeoPoint
from city_quest.providers.contracts import NearbyPlacesRequest, PlaceDetailsRequest, PlaceSearchRequest
from city_quest.providers.places.amap import AmapPlacesProvider, AmapUsageTracker
from city_quest.providers.places.factory import build_places_provider


def _settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "app_env": "test",
        "places_provider": "amap",
        "amap_web_service_key": "test-only-key",
        "amap_max_retries": 0,
        **overrides,
    }
    return Settings(**values)


def _poi(
    *,
    place_id: str = "B0TESTPOI",
    location: str | None = "112.9388,28.2282",
    name: str = "长沙测试文化馆",
) -> dict:
    item = {
        "id": place_id,
        "name": name,
        "type": "风景名胜;风景名胜相关;文化景观",
        "typecode": "110000",
        "address": "长沙市测试区示例路 1 号",
        "cityname": "长沙市",
        "adname": "测试区",
        "tel": "0731-00000000",
    }
    if location is not None:
        item["location"] = location
    return item


def _payload(pois: list[dict], *, status="1", infocode="10000", info="OK") -> dict:
    return {"status": status, "infocode": infocode, "info": info, "count": str(len(pois)), "pois": pois}


def test_factory_and_actual_call_without_key_return_provider_not_configured() -> None:
    provider = build_places_provider(Settings(_env_file=None, places_provider="none"))
    request = PlaceSearchRequest(keywords="橘子洲", city="长沙市")

    with pytest.raises(ProviderError) as unselected:
        asyncio.run(provider.search_places(request))
    assert unselected.value.code == ErrorCode.PROVIDER_NOT_CONFIGURED

    missing_key = AmapPlacesProvider(Settings(_env_file=None, places_provider="amap"))
    try:
        with pytest.raises(ProviderError) as missing:
            asyncio.run(missing_key.search_places(request))
        assert missing.value.code == ErrorCode.PROVIDER_NOT_CONFIGURED
        assert missing_key.call_records[0].provider_error_code == "provider_not_configured"
    finally:
        asyncio.run(missing_key.aclose())


def test_keyword_search_uses_documented_endpoint_params_and_maps_provider_fields() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_payload([_poi()]),
            headers={"X-Request-ID": "amap-request-1"},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AmapPlacesProvider(_settings(), client=client)
    try:
        result = asyncio.run(provider.search_places(PlaceSearchRequest(
            keywords="橘子洲", city="长沙市", city_limit=True, categories=["风景名胜"], limit=20,
        ), request_id="request-1", correlation_id="correlation-1"))
    finally:
        asyncio.run(client.aclose())

    request = seen[0]
    query = dict(httpx.QueryParams(request.url.query))
    assert request.url.host == "restapi.amap.com"
    assert request.url.path == "/v3/place/text"
    assert query["keywords"] == "橘子洲"
    assert query["city"] == "长沙市"
    assert query["citylimit"] == "true"
    assert query["offset"] == "20"
    assert query["types"] == "风景名胜"
    assert "test-only-key" not in request.url.path
    assert result.is_mock is False
    assert result.places[0].provider_place_id == "B0TESTPOI"
    assert result.places[0].coordinates.coordinate_system == "GCJ02"
    assert result.places[0].city_name == "长沙市"
    assert result.places[0].typecode == "110000"
    assert provider.call_records[0].status == "succeeded"
    assert provider.call_records[0].provider_request_id == "amap-request-1"
    assert provider.call_records[0].request_id == "request-1"
    assert "橘子洲" not in provider.call_records[0].model_dump_json()


def test_nearby_search_converts_input_to_gcj02_and_validates_provider_pagination() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_payload([_poi()]))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AmapPlacesProvider(_settings(), client=client)
    center = GeoPoint(longitude=112.9388, latitude=28.2282, coordinate_system="WGS84")
    try:
        result = asyncio.run(provider.search_nearby(NearbyPlacesRequest(
            center={
                "longitude": center.longitude,
                "latitude": center.latitude,
                "coordinate_system": center.coordinate_system.value,
            },
            radius_m=800,
            categories=["风景名胜"],
            limit=30,
        )))
    finally:
        asyncio.run(client.aclose())

    query = dict(httpx.QueryParams(seen[0].url.query))
    assert seen[0].url.path == "/v3/place/around"
    assert query["radius"] == "800"
    assert query["offset"] == "25"
    assert query["types"] == "风景名胜"
    longitude, latitude = map(float, query["location"].split(","))
    assert longitude > center.longitude
    assert latitude != center.latitude
    assert query["location"] == "112.944250,28.224692"
    assert result.places


def test_detail_lookup_uses_documented_id_endpoint() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_payload([_poi()]))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AmapPlacesProvider(_settings(), client=client)
    try:
        details = asyncio.run(provider.get_place_details(PlaceDetailsRequest(provider_place_id="B0TESTPOI")))
    finally:
        asyncio.run(client.aclose())
    query = dict(httpx.QueryParams(seen[0].url.query))
    assert seen[0].url.path == "/v3/place/detail"
    assert query["id"] == "B0TESTPOI"
    assert details.place.provider_place_id == "B0TESTPOI"


@pytest.mark.parametrize(
    ("infocode", "expected_code", "status", "retryable"),
    [
        ("10001", ErrorCode.AUTHENTICATION_FAILED, 502, False),
        ("10003", ErrorCode.RATE_LIMITED, 429, False),
        ("10004", ErrorCode.RATE_LIMITED, 429, True),
        ("20000", ErrorCode.INVALID_REQUEST, 422, False),
        ("10016", ErrorCode.PROVIDER_UNAVAILABLE, 503, True),
    ],
)
def test_amap_infocode_errors_are_normalized(infocode, expected_code, status, retryable) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, json=_payload([], status="0", infocode=infocode, info="provider detail")),
    ))
    provider = AmapPlacesProvider(_settings(), client=client)
    try:
        with pytest.raises(ProviderError) as error:
            asyncio.run(provider.search_places(PlaceSearchRequest(keywords="天心阁", city="长沙市")))
    finally:
        asyncio.run(client.aclose())
    assert error.value.code == expected_code
    assert error.value.status_code == status
    assert error.value.retryable is retryable
    assert "provider detail" not in str(error.value)
    assert provider.call_records[0].provider_error_code == infocode


def test_timeout_retries_within_configured_bound_and_records_attempts() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("transient")
        return httpx.Response(200, json=_payload([_poi()]))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AmapPlacesProvider(_settings(amap_max_retries=1), client=client)
    try:
        result = asyncio.run(provider.search_places(PlaceSearchRequest(keywords="橘子洲", city="长沙市")))
    finally:
        asyncio.run(client.aclose())
    assert len(result.places) == 1
    assert attempts == 2
    assert [record.status for record in provider.call_records] == ["failed", "succeeded"]
    assert provider.call_records[0].provider_error_code == "timeout"


def test_invalid_location_is_not_treated_as_navigable_poi() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, json=_payload([
            _poi(location="999.0,28.2282"),
            {"id": "bad", "name": "   ", "location": "112,28"},
        ])),
    ))
    provider = AmapPlacesProvider(_settings(), client=client)
    try:
        result = asyncio.run(provider.search_places(PlaceSearchRequest(keywords="岳麓山", city="长沙市")))
    finally:
        asyncio.run(client.aclose())
    assert len(result.places) == 1
    assert result.places[0].coordinates is None
    assert any("not navigable" in warning for warning in result.warnings)


def test_local_quota_is_configurable_and_records_budget_rejection() -> None:
    tracker = AmapUsageTracker(max_calls_per_minute=1, max_calls_per_day=2)
    tracker.claim_attempt()
    with pytest.raises(ProviderError) as error:
        tracker.claim_attempt()
    assert error.value.code == ErrorCode.RATE_LIMITED
    assert tracker.total_calls_today == 1
