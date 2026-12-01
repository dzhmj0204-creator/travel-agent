from __future__ import annotations

import math
import time
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from travel_agent.domain.common import GeoPoint
from travel_agent.domain.tools import ToolErrorCode, ToolResult


TOOL_NAME = "route"
SOURCE = "estimate"
EARTH_RADIUS_KM = 6371.0088
ROAD_FACTOR = 1.25
SPEED_KM_PER_HOUR: dict[str, float] = {
    "walk": 4.5,
    "transit": 20.0,
    "drive": 35.0,
    "other": 15.0,
}


class RouteQuery(BaseModel):
    """路线估算请求。"""

    origin: GeoPoint
    destination: GeoPoint
    mode: Literal["walk", "transit", "drive", "other"] = "walk"


class RouteEstimate(BaseModel):
    """路线距离与耗时估算。"""

    distance_km: float = Field(ge=0)
    minutes: int = Field(ge=0)
    mode: str
    source: str


@runtime_checkable
class RouteProvider(Protocol):
    def estimate(self, query: RouteQuery) -> ToolResult:
        """永不抛异常，始终返回 ToolResult。"""


def haversine_km(origin: GeoPoint, destination: GeoPoint) -> float:
    """计算两点之间的大圆距离，单位为公里。"""

    origin_lat = math.radians(origin.latitude)
    destination_lat = math.radians(destination.latitude)
    delta_lat = destination_lat - origin_lat
    delta_lon = math.radians(destination.longitude - origin.longitude)

    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(origin_lat)
        * math.cos(destination_lat)
        * math.sin(delta_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


class HaversineRouteProvider:
    """用大圆距离乘道路系数估算路线，并非真实路径规划。"""

    def estimate(self, query: RouteQuery) -> ToolResult:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        try:
            distance_km = haversine_km(
                query.origin, query.destination
            ) * ROAD_FACTOR
            minutes = 0
            if distance_km > 0:
                speed = SPEED_KM_PER_HOUR[query.mode]
                minutes = math.ceil(distance_km / speed * 60)
            estimate = RouteEstimate(
                distance_km=round(distance_km, 3),
                minutes=minutes,
                mode=query.mode,
                source=SOURCE,
            )
        except Exception as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message=f"路线估算失败：{exc}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        return ToolResult.success(
            tool=TOOL_NAME,
            data=estimate.model_dump(mode="json"),
            latency_ms=elapsed_ms(),
            source=SOURCE,
        )


class StaticRouteProvider:
    """返回固定结果的路线提供者，用于测试与离线演示。"""

    def __init__(self, result: ToolResult) -> None:
        self._result = result
        self.calls: list[RouteQuery] = []

    def estimate(self, query: RouteQuery) -> ToolResult:
        self.calls.append(query)
        return self._result
