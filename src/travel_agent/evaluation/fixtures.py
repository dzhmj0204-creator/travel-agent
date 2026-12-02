from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from travel_agent.data.curated_pois import pois_for_city
from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.graph.builder import build_trip_graph
from travel_agent.tools.curated_poi import CuratedPoiProvider
from travel_agent.tools.poi import PoiCandidate, StaticPoiProvider
from travel_agent.tools.weather import FakeWeatherProvider
from travel_agent.domain.common import GeoPoint


DEFAULT_START = date(2026, 12, 2)

_DAY_NAMES = ["西湖", "灵隐寺", "西溪国家湿地公园", "河坊街", "浙江省博物馆", "雷峰塔"]


def request_payload(
    *,
    city: str | None = "杭州",
    start: date | None = DEFAULT_START,
    days: int | None = 3,
    budget_yuan: int | None = 2000,
    preferences: tuple[str, ...] = ("自然风景",),
    pace: str | None = "relaxed",
    notes: tuple[str, ...] = (),
) -> dict[str, Any]:
    """构造 TravelRequestDraft 的模型输出。"""

    return {
        "city": city,
        "start_date": start.isoformat() if start is not None else None,
        "days": days,
        "budget_yuan": budget_yuan,
        "preferences": list(preferences),
        "pace": pace,
        "notes": list(notes),
    }


def curated_names(city: str) -> list[str]:
    return [str(entry["name"]) for entry in pois_for_city(city)]


def _curated_entry(city: str, name: str) -> dict[str, Any]:
    for entry in pois_for_city(city):
        if entry["name"] == name:
            return entry
    raise KeyError(f"内置快照没有 {city} 的景点 {name}")


def attraction_payload(
    city: str,
    name: str,
    *,
    ticket_yuan: int = 50,
    visit_minutes: int = 90,
    include_evidence: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "visit_minutes": visit_minutes,
        "ticket_yuan": ticket_yuan,
        "notes": None,
    }
    if include_evidence:
        entry = _curated_entry(city, name)
        payload.update(
            {
                "address": entry["address"],
                "category": entry["category"],
                "location": {
                    "longitude": entry["longitude"],
                    "latitude": entry["latitude"],
                },
            }
        )
    return payload


def day_payload(
    index: int,
    *,
    city: str = "杭州",
    start: date = DEFAULT_START,
    names: list[str] | None = None,
    hotel_yuan: int = 300,
    include_breakfast: bool = False,
) -> dict[str, Any]:
    selected = names or [
        _DAY_NAMES[(index * 2) % len(_DAY_NAMES)],
        _DAY_NAMES[(index * 2 + 1) % len(_DAY_NAMES)],
    ]
    meals: list[dict[str, Any]] = []
    if include_breakfast:
        meals.append({"slot": "breakfast", "name": "酒店早餐", "estimated_yuan": 0})
    meals.extend(
        [
            {"slot": "lunch", "name": "本地午餐", "estimated_yuan": 50},
            {"slot": "dinner", "name": "本地晚餐", "estimated_yuan": 80},
        ]
    )
    return {
        "date": (start + timedelta(days=index)).isoformat(),
        "day_index": index,
        "summary": f"第 {index + 1} 天",
        "attractions": [attraction_payload(city, name) for name in selected],
        "meals": meals,
        "hotel": {"name": "市中心酒店", "estimated_yuan_per_night": hotel_yuan},
        "transport": [],
        "notes": [],
    }


def itinerary_payload(
    *,
    city: str = "杭州",
    start: date = DEFAULT_START,
    days: int = 3,
    names_by_day: list[list[str]] | None = None,
    hotel_yuan: int = 300,
    include_breakfast: bool = False,
) -> dict[str, Any]:
    """构造与日期、天数、城市一致的 ItineraryDraft 输出。"""

    names = names_by_day or [
        [
            _DAY_NAMES[(index * 2) % len(_DAY_NAMES)],
            _DAY_NAMES[(index * 2 + 1) % len(_DAY_NAMES)],
        ]
        for index in range(days)
    ]
    if len(names) != days:
        raise ValueError("names_by_day 数量必须等于 days")
    return {
        "city": city,
        "start_date": start.isoformat(),
        "days": [
            day_payload(
                index,
                city=city,
                start=start,
                names=names[index],
                hotel_yuan=hotel_yuan,
                include_breakfast=include_breakfast,
            )
            for index in range(days)
        ],
        "overall_suggestions": ["早晚温差较大，带一件外套。"],
    }


class ScriptedLLM:
    """按 JSON Schema 标题分派的确定性模型替身。"""

    def __init__(self) -> None:
        self._queues: dict[str, list[Any]] = {}
        self.calls: list[dict[str, Any]] = []
        self.calls_by_kind: dict[str, int] = {}

    def load(self, responses: dict[str, tuple[Any, ...]]) -> None:
        for kind, items in responses.items():
            if self._queues.get(kind):
                raise AssertionError(f"{kind} 上一轮仍有未消费响应")
            self._queues[kind] = list(items)

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        on_token=None,
    ) -> dict[str, Any]:
        kind = str(json_schema.get("title") or "unknown")
        self.calls.append(
            {
                "kind": kind,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        self.calls_by_kind[kind] = self.calls_by_kind.get(kind, 0) + 1
        queue = self._queues.get(kind) or []
        if not queue:
            raise AssertionError(f"{kind} 没有剩余脚本化响应")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        if on_token is not None:
            import json

            on_token(json.dumps(item, ensure_ascii=False))
        return item

    def pending(self) -> dict[str, int]:
        return {
            kind: len(items)
            for kind, items in self._queues.items()
            if items
        }

    def load_calls(self, kind: str) -> list[dict[str, Any]]:
        return [call for call in self.calls if call["kind"] == kind]


def success_weather() -> FakeWeatherProvider:
    days = [
        {
            "date": (DEFAULT_START + timedelta(days=offset)).isoformat(),
            "condition": ["晴", "多云", "小雨"][offset % 3],
            "temp_high_c": 15 + offset,
            "temp_low_c": 6 + offset,
            "precipitation_probability": 10 + offset * 15,
        }
        for offset in range(10)
    ]
    return FakeWeatherProvider(
        ToolResult.success(tool="weather", data=days, source="fake")
    )


def failed_weather() -> FakeWeatherProvider:
    return FakeWeatherProvider(
        ToolResult.failure(
            tool="weather",
            error_code=ToolErrorCode.HTTP_ERROR,
            message="模拟天气服务不可用",
            source="fake",
        )
    )


class ProviderBundle:
    def __init__(self, *, weather, poi) -> None:
        self.weather = weather
        self.poi = poi


def build_providers(kind: str, *, city: str = "杭州") -> ProviderBundle:
    if kind == "default":
        return ProviderBundle(weather=success_weather(), poi=CuratedPoiProvider())
    if kind == "weather_down":
        return ProviderBundle(weather=failed_weather(), poi=CuratedPoiProvider())
    if kind == "poi_down":
        return ProviderBundle(weather=success_weather(), poi=StaticPoiProvider([]))
    if kind == "poi_mismatch":
        return ProviderBundle(
            weather=success_weather(),
            poi=StaticPoiProvider(
                [
                    PoiCandidate(
                        name="测试广场",
                        address=f"{city}市测试路1号",
                        category="休闲",
                        location=GeoPoint(longitude=120.0, latitude=30.0),
                        source="fake",
                    )
                ]
            ),
        )
    raise ValueError(f"未知的 provider 场景：{kind}")


def build_factory(llm: ScriptedLLM, providers: ProviderBundle):
    def factory(sink, metrics):
        return build_trip_graph(
            llm,
            weather=providers.weather,
            poi=providers.poi,
            max_attempts=2,
            max_plan_attempts=2,
            metrics=metrics,
            sink=sink,
        )

    return factory
