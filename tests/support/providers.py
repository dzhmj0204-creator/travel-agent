from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from travel_agent.domain.common import GeoPoint
from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.tools.poi import PoiCandidate, StaticPoiProvider
from travel_agent.tools.route import StaticRouteProvider
from travel_agent.tools.weather import FakeWeatherProvider, WeatherDay


class FakeLLM:
    """按顺序返回预设结果的模型替身，可注入异常模拟失败。"""

    def __init__(self, responses: Iterable[dict[str, Any] | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    @classmethod
    def returning(cls, payload: dict[str, Any]) -> "FakeLLM":
        return cls([payload])

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        on_token=None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "json_schema": json_schema,
            }
        )
        if not self._responses:
            raise AssertionError("FakeLLM 没有剩余响应")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if on_token is not None:
            import json

            on_token(json.dumps(item, ensure_ascii=False))
        return item


def weather_days(
    *,
    start_date: date = date(2026, 12, 2),
    count: int = 3,
) -> list[WeatherDay]:
    conditions = ["晴", "多云", "小雨"]
    return [
        WeatherDay(
            date=start_date + timedelta(days=offset),
            condition=conditions[offset % len(conditions)],
            temp_high_c=15 + offset,
            temp_low_c=6 + offset,
            precipitation_probability=10 + offset * 15,
        )
        for offset in range(count)
    ]


def weather_provider(
    *,
    days: list[WeatherDay] | None = None,
    failure: tuple[ToolErrorCode, str] | None = None,
) -> FakeWeatherProvider:
    if failure is not None:
        code, message = failure
        return FakeWeatherProvider(
            ToolResult.failure(
                tool="weather",
                error_code=code,
                message=message,
                source="fake",
            )
        )
    payload = weather_days() if days is None else days
    return FakeWeatherProvider(
        ToolResult.success(
            tool="weather",
            data=[day.model_dump(mode="json") for day in payload],
            source="fake",
        )
    )


def poi_candidates(city: str = "杭州") -> list[PoiCandidate]:
    return [
        PoiCandidate(
            name="西湖",
            address=f"{city}市西湖区",
            location=GeoPoint(longitude=120.1500, latitude=30.2400),
            category="attraction",
            source="fake",
        ),
        PoiCandidate(
            name="灵隐寺",
            address=f"{city}市西湖区灵隐路",
            location=GeoPoint(longitude=120.1010, latitude=30.2410),
            category="attraction",
            source="fake",
        ),
        PoiCandidate(
            name="西溪国家湿地公园",
            address=f"{city}市西湖区天目山路",
            location=GeoPoint(longitude=120.0700, latitude=30.2700),
            category="attraction",
            source="fake",
        ),
        PoiCandidate(
            name="河坊街",
            address=f"{city}市上城区河坊街",
            location=GeoPoint(longitude=120.1690, latitude=30.2420),
            category="attraction",
            source="fake",
        ),
        PoiCandidate(
            name="雷峰塔",
            address=f"{city}市西湖区南山路",
            location=GeoPoint(longitude=120.1490, latitude=30.2310),
            category="attraction",
            source="fake",
        ),
    ]


def poi_provider(
    candidates: list[PoiCandidate] | None = None,
) -> StaticPoiProvider:
    return StaticPoiProvider(poi_candidates() if candidates is None else candidates)


def route_provider(
    *,
    distance_km: float = 3.2,
    minutes: int = 18,
    failure: tuple[ToolErrorCode, str] | None = None,
) -> StaticRouteProvider:
    if failure is not None:
        code, message = failure
        return StaticRouteProvider(
            ToolResult.failure(
                tool="route",
                error_code=code,
                message=message,
                source="fake",
            )
        )
    return StaticRouteProvider(
        ToolResult.success(
            tool="route",
            data={
                "distance_km": distance_km,
                "minutes": minutes,
                "mode": "walk",
                "source": "fake",
            },
            source="fake",
        )
    )
