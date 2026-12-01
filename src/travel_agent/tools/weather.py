from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from travel_agent.domain.tools import ToolErrorCode, ToolResult


TOOL_NAME = "weather"
SOURCE = "open-meteo"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
MAX_FORECAST_DAYS = 16


WMO_CONDITIONS: dict[int, str] = {
    0: "晴",
    1: "大部晴朗",
    2: "多云",
    3: "阴",
    45: "雾",
    48: "雾凇",
    51: "小毛毛雨",
    53: "毛毛雨",
    55: "强毛毛雨",
    56: "冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "雪粒",
    80: "小阵雨",
    81: "阵雨",
    82: "强阵雨",
    85: "小阵雪",
    86: "强阵雪",
    95: "雷阵雨",
    96: "雷阵雨伴小冰雹",
    99: "雷阵雨伴大冰雹",
}


def describe_weather_code(code: int) -> str:
    return WMO_CONDITIONS.get(code, f"未知天气({code})")


def _round_temp(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _today_in_shanghai() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


class WeatherQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: str = Field(min_length=1)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def _check_range(self) -> "WeatherQuery":
        if self.end_date < self.start_date:
            raise ValueError("end_date 不能早于 start_date")
        return self

    @property
    def day_count(self) -> int:
        return (self.end_date - self.start_date).days + 1


class WeatherDay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    condition: str
    temp_high_c: int
    temp_low_c: int
    precipitation_probability: int | None = Field(default=None, ge=0, le=100)


@runtime_checkable
class WeatherProvider(Protocol):
    def fetch(self, query: WeatherQuery) -> ToolResult:
        """Never raise; always return a ToolResult."""


class OpenMeteoWeatherProvider:
    """免密钥天气数据源：先地理编码取坐标，再查日预报。"""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        http_client: httpx.Client | None = None,
        today_fn: Callable[[], date] = _today_in_shanghai,
    ) -> None:
        self._today_fn = today_fn
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch(self, query: WeatherQuery) -> ToolResult:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        window_error = self._check_window(query)
        if window_error is not None:
            return window_error

        try:
            geo_payload = self._get_json(
                GEOCODE_URL,
                {
                    "name": query.city,
                    "count": 1,
                    "language": "zh",
                    "format": "json",
                },
            )
        except _UpstreamError as exc:
            return exc.to_result(elapsed_ms())

        results = geo_payload.get("results") or []
        if not results:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.EMPTY_RESULT,
                message=f"未找到城市：{query.city}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        location = results[0]
        try:
            forecast_payload = self._get_json(
                FORECAST_URL,
                {
                    "latitude": location["latitude"],
                    "longitude": location["longitude"],
                    "daily": (
                        "weather_code,temperature_2m_max,"
                        "temperature_2m_min,precipitation_probability_max"
                    ),
                    "timezone": "Asia/Shanghai",
                    "start_date": query.start_date.isoformat(),
                    "end_date": query.end_date.isoformat(),
                },
            )
        except _UpstreamError as exc:
            return exc.to_result(elapsed_ms())

        try:
            days = self._parse_days(forecast_payload)
        except ValueError as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message=str(exc),
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        return ToolResult.success(
            tool=TOOL_NAME,
            data=[day.model_dump(mode="json") for day in days],
            latency_ms=elapsed_ms(),
            source=SOURCE,
        )

    def _check_window(self, query: WeatherQuery) -> ToolResult | None:
        today = self._today_fn()
        latest = today + timedelta(days=MAX_FORECAST_DAYS)
        if query.start_date < today:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNSUPPORTED,
                message=f"只支持 {today} 及之后的天气，历史天气不在本工具范围",
                source=SOURCE,
            )
        if query.end_date > latest:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNSUPPORTED,
                message=f"只支持未来 {MAX_FORECAST_DAYS} 天内的预报，最晚为 {latest}",
                source=SOURCE,
            )
        return None

    def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.get(url, params=params)
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise _UpstreamError(
                ToolErrorCode.TIMEOUT, f"请求超时：{exc!r}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise _UpstreamError(
                ToolErrorCode.HTTP_ERROR,
                f"上游返回 HTTP {exc.response.status_code}",
            ) from exc
        except httpx.RequestError as exc:
            raise _UpstreamError(
                ToolErrorCode.HTTP_ERROR, f"网络请求失败：{exc!r}"
            ) from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise _UpstreamError(
                ToolErrorCode.UNKNOWN, "上游返回内容不是 JSON"
            ) from exc

        if not isinstance(payload, dict):
            raise _UpstreamError(ToolErrorCode.UNKNOWN, "上游 JSON 顶层不是对象")
        return payload

    @staticmethod
    def _parse_days(payload: dict[str, Any]) -> list[WeatherDay]:
        daily = payload.get("daily")
        if not isinstance(daily, dict):
            raise ValueError("预报结果缺少 daily 字段")

        try:
            dates = daily["time"]
            codes = daily["weather_code"]
            highs = daily["temperature_2m_max"]
            lows = daily["temperature_2m_min"]
        except KeyError as exc:
            raise ValueError(f"预报结果缺少字段：{exc}") from exc

        probs = daily.get("precipitation_probability_max") or [None] * len(dates)
        lengths = {len(dates), len(codes), len(highs), len(lows), len(probs)}
        if len(lengths) != 1:
            raise ValueError("预报各数组长度不一致")
        if not dates:
            raise ValueError("预报结果为空")

        return [
            WeatherDay(
                date=date.fromisoformat(dates[i]),
                condition=describe_weather_code(int(codes[i])),
                temp_high_c=_round_temp(float(highs[i])),
                temp_low_c=_round_temp(float(lows[i])),
                precipitation_probability=probs[i],
            )
            for i in range(len(dates))
        ]


class _UpstreamError(Exception):
    def __init__(self, code: ToolErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_result(self, latency_ms: int) -> ToolResult:
        return ToolResult.failure(
            tool=TOOL_NAME,
            error_code=self.code,
            message=self.message,
            latency_ms=latency_ms,
            source=SOURCE,
        )


class FakeWeatherProvider:
    """确定性替身：测试与离线演示使用。"""

    def __init__(self, result: ToolResult) -> None:
        self._result = result
        self.calls: list[WeatherQuery] = []

    def fetch(self, query: WeatherQuery) -> ToolResult:
        self.calls.append(query)
        return self._result
