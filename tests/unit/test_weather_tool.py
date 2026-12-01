from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from pydantic import ValidationError

from travel_agent.domain.tools import ToolErrorCode
from travel_agent.tools.weather import (
    OpenMeteoWeatherProvider,
    WeatherQuery,
)


TODAY = date(2026, 12, 1)


def _query(start: str = "2026-12-02", end: str = "2026-12-04") -> WeatherQuery:
    return WeatherQuery(
        city="杭州",
        start_date=date.fromisoformat(start),
        end_date=date.fromisoformat(end),
    )


def _provider(handler, *, today: date = TODAY):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenMeteoWeatherProvider(http_client=client, today_fn=lambda: today)
    return provider, client


def _daily_payload() -> dict:
    return {
        "daily": {
            "time": ["2026-12-02", "2026-12-03", "2026-12-04"],
            "weather_code": [53, 3, 95],
            "temperature_2m_max": [19.4, 22.8, 25.5],
            "temperature_2m_min": [9.1, 12.3, 13.8],
            "precipitation_probability_max": [69, 6, None],
        }
    }


def test_fetch_returns_three_days() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "geocoding-api.open-meteo.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"latitude": 30.29365, "longitude": 120.16142}
                    ]
                },
            )
        assert request.url.host == "api.open-meteo.com"
        return httpx.Response(200, json=_daily_payload())

    provider, client = _provider(handler)
    result = provider.fetch(_query())
    client.close()

    assert result.ok is True
    assert result.source == "open-meteo"
    assert result.latency_ms >= 0
    assert len(result.data) == 3
    assert result.data[0]["condition"] == "毛毛雨"
    assert result.data[1]["condition"] == "阴"
    assert result.data[0]["temp_high_c"] == 19
    assert result.data[1]["temp_high_c"] == 23
    assert result.data[0]["precipitation_probability"] == 69
    assert result.data[2]["precipitation_probability"] is None
    json.dumps(result.model_dump(mode="json"), ensure_ascii=False)


def test_unknown_city_returns_empty_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    provider, client = _provider(handler)
    result = provider.fetch(_query())
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.EMPTY_RESULT
    assert "杭州" in (result.message or "")


def test_upstream_http_error_is_wrapped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    provider, client = _provider(handler)
    result = provider.fetch(_query())
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.HTTP_ERROR
    assert "500" in (result.message or "")


def test_timeout_is_wrapped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow upstream", request=request)

    provider, client = _provider(handler)
    result = provider.fetch(_query())
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.TIMEOUT


def test_beyond_forecast_window_is_unsupported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("超窗口时不应发起网络请求")

    provider, client = _provider(handler)
    result = provider.fetch(_query(start="2026-12-20", end="2026-12-22"))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.UNSUPPORTED
    assert "16" in (result.message or "")


def test_past_date_is_unsupported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("历史日期不应发起网络请求")

    provider, client = _provider(handler)
    result = provider.fetch(_query(start="2026-11-20", end="2026-11-22"))
    client.close()

    assert result.ok is False
    assert result.error_code == ToolErrorCode.UNSUPPORTED


def test_reversed_range_is_rejected_at_query_level() -> None:
    with pytest.raises(ValidationError):
        WeatherQuery(
            city="杭州",
            start_date=date(2026, 12, 5),
            end_date=date(2026, 12, 3),
        )
