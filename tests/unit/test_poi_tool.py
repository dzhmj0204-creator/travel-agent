from __future__ import annotations

import httpx

from travel_agent.domain.tools import ToolErrorCode
from travel_agent.tools.poi import (
    USER_AGENT,
    NominatimPoiProvider,
    PoiCandidate,
    PoiQuery,
    StaticPoiProvider,
)


def _provider(handler) -> tuple[NominatimPoiProvider, httpx.Client]:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = NominatimPoiProvider(http_client=client)
    return provider, client


def _item(
    name: str,
    *,
    latitude: str = "30.2500",
    longitude: str = "120.1500",
    category: str = "attraction",
) -> dict[str, str]:
    return {
        "name": name,
        "display_name": f"{name}, 杭州市, 浙江省, 中国",
        "lat": latitude,
        "lon": longitude,
        "type": category,
    }


def test_two_keywords_merge_and_deduplicate() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "nominatim.openstreetmap.org"
        assert request.headers["User-Agent"] == USER_AGENT
        assert request.url.params["format"] == "jsonv2"
        assert request.url.params["accept-language"] == "zh-CN"
        keyword = request.url.params["q"].split(" ")[0]
        requested.append(keyword)
        if keyword == "博物馆":
            return httpx.Response(
                200,
                json=[
                    _item("西湖博物馆"),
                    _item("浙江省博物馆", category="museum"),
                ],
            )
        return httpx.Response(
            200,
            json=[
                _item("西湖博物馆"),
                _item("西湖", category="park"),
            ],
        )

    provider, client = _provider(handler)
    result = provider.fetch(
        PoiQuery(city="杭州", keywords=["博物馆", "公园"], limit=5)
    )
    client.close()

    assert result.ok is True
    assert result.source == "nominatim"
    assert requested == ["博物馆", "公园"]
    assert [candidate["name"] for candidate in result.data] == [
        "西湖博物馆",
        "浙江省博物馆",
        "西湖",
    ]
    assert result.data[0]["location"] == {
        "longitude": 120.15,
        "latitude": 30.25,
    }
    assert result.data[0]["source"] == "nominatim"


def test_limit_truncates_results_and_is_sent_upstream() -> None:
    seen_limits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_limits.append(request.url.params["limit"])
        return httpx.Response(
            200,
            json=[
                _item("景点一"),
                _item("景点二"),
                _item("景点三"),
                _item("景点四"),
            ],
        )

    provider, client = _provider(handler)
    result = provider.fetch(PoiQuery(city="杭州", keywords=["景点"], limit=2))
    client.close()

    assert result.ok is True
    assert len(result.data) == 2
    assert seen_limits == ["2"]


def test_empty_results_return_empty_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    provider, client = _provider(handler)
    result = provider.fetch(PoiQuery(city="杭州", keywords=["不存在的地方"]))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.EMPTY_RESULT


def test_http_500_returns_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    provider, client = _provider(handler)
    result = provider.fetch(PoiQuery(city="杭州", keywords=["博物馆"]))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.HTTP_ERROR
    assert "500" in (result.message or "")


def test_rate_limit_message_mentions_throttling() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="too many requests")

    provider, client = _provider(handler)
    result = provider.fetch(PoiQuery(city="杭州", keywords=["博物馆"]))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.HTTP_ERROR
    assert "限流" in (result.message or "")


def test_read_timeout_returns_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow upstream", request=request)

    provider, client = _provider(handler)
    result = provider.fetch(PoiQuery(city="杭州", keywords=["博物馆"]))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.TIMEOUT


def test_missing_field_returns_unknown() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"name": "缺字段景点"}])

    provider, client = _provider(handler)
    result = provider.fetch(PoiQuery(city="杭州", keywords=["景点"]))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.UNKNOWN


def test_static_provider_matches_keywords_and_applies_limit() -> None:
    provider = StaticPoiProvider(
        [
            PoiCandidate(name="西湖", category="park", source="static"),
            PoiCandidate(name="西湖博物馆", category="museum", source="static"),
            PoiCandidate(name="灵隐寺", category="temple", source="static"),
        ]
    )
    result = provider.fetch(PoiQuery(city="杭州", keywords=["西湖"], limit=1))

    assert result.ok is True
    assert result.source == "static"
    assert [candidate["name"] for candidate in result.data] == ["西湖"]
    assert len(provider.calls) == 1
