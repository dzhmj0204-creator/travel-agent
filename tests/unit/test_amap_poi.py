from __future__ import annotations

import httpx

from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.tools.amap_poi import (
    AmapPoiProvider,
    FallbackPoiProvider,
    build_poi_provider,
)
from travel_agent.tools.curated_poi import CuratedPoiProvider
from travel_agent.tools.poi import PoiProvider, PoiQuery


def _provider(handler, *, api_key: str = "test-key") -> AmapPoiProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return AmapPoiProvider(api_key=api_key, http_client=client)


def test_amap_success_parses_location_and_category() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["city"] == "杭州"
        assert request.url.params["key"] == "test-key"
        return httpx.Response(
            200,
            json={
                "status": "1",
                "info": "OK",
                "infocode": "10000",
                "pois": [
                    {
                        "name": "西湖风景名胜区",
                        "address": "龙井路1号",
                        "location": "120.148500,30.243100",
                        "type": "风景名胜;公园",
                    }
                ],
            },
        )

    result = _provider(handler).fetch(PoiQuery(city="杭州", limit=5))

    assert result.ok
    assert result.source == "amap"
    assert result.data[0]["name"] == "西湖风景名胜区"
    assert result.data[0]["category"] == "风景名胜"
    assert result.data[0]["location"] == {
        "longitude": 120.1485,
        "latitude": 30.2431,
    }


def test_amap_empty_pois_returns_empty_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "1", "info": "OK", "infocode": "10000", "pois": []},
        )

    result = _provider(handler).fetch(PoiQuery(city="杭州"))

    assert not result.ok
    assert result.error_code == ToolErrorCode.EMPTY_RESULT


def test_amap_invalid_key_maps_to_invalid_params() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "0",
                "info": "INVALID_USER_KEY",
                "infocode": "10001",
            },
        )

    result = _provider(handler).fetch(PoiQuery(city="杭州"))

    assert not result.ok
    assert result.error_code == ToolErrorCode.INVALID_PARAMS
    assert "10001" in result.message


def test_amap_quota_maps_to_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "0",
                "info": "DAILY_QUERY_OVER_LIMIT",
                "infocode": "10003",
            },
        )

    result = _provider(handler).fetch(PoiQuery(city="杭州"))

    assert not result.ok
    assert result.error_code == ToolErrorCode.HTTP_ERROR


def test_amap_timeout_is_captured() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout", request=request)

    result = _provider(handler).fetch(PoiQuery(city="杭州"))

    assert not result.ok
    assert result.error_code == ToolErrorCode.TIMEOUT


def test_amap_malformed_location_is_captured() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "1",
                "info": "OK",
                "infocode": "10000",
                "pois": [
                    {
                        "name": "坏数据",
                        "address": "",
                        "location": "not-a-coordinate",
                        "type": "风景名胜",
                    }
                ],
            },
        )

    result = _provider(handler).fetch(PoiQuery(city="杭州"))

    assert not result.ok
    assert result.error_code == ToolErrorCode.UNKNOWN


class _FailingPoiProvider:
    def __init__(self, result: ToolResult) -> None:
        self._result = result
        self.calls: list[PoiQuery] = []

    def fetch(self, query: PoiQuery) -> ToolResult:
        self.calls.append(query)
        return self._result


def test_fallback_uses_curated_snapshot_when_primary_fails() -> None:
    primary = _FailingPoiProvider(
        ToolResult.failure(
            tool="poi",
            error_code=ToolErrorCode.TIMEOUT,
            message="超时",
        )
    )
    provider = FallbackPoiProvider(
        primary=primary,
        fallback=CuratedPoiProvider(),
    )

    result = provider.fetch(PoiQuery(city="杭州", limit=3))

    assert result.ok
    assert result.source == "curated-static"
    assert "已回退" in result.message
    assert len(primary.calls) == 1


def test_fallback_returns_primary_error_when_both_fail() -> None:
    primary = _FailingPoiProvider(
        ToolResult.failure(
            tool="poi",
            error_code=ToolErrorCode.HTTP_ERROR,
            message="500",
        )
    )
    fallback = _FailingPoiProvider(
        ToolResult.failure(
            tool="poi",
            error_code=ToolErrorCode.EMPTY_RESULT,
            message="无快照",
        )
    )

    result = FallbackPoiProvider(primary=primary, fallback=fallback).fetch(
        PoiQuery(city="杭州")
    )

    assert not result.ok
    assert result.error_code == ToolErrorCode.HTTP_ERROR


def test_build_poi_provider_without_key_uses_snapshot() -> None:
    provider = build_poi_provider(None)

    assert isinstance(provider, CuratedPoiProvider)


def test_build_poi_provider_with_key_uses_fallback_wrapper() -> None:
    provider = build_poi_provider("key")

    assert isinstance(provider, FallbackPoiProvider)
    assert isinstance(provider, PoiProvider)
