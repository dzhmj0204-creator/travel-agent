from __future__ import annotations

import time

from travel_agent.data.curated_pois import pois_for_city
from travel_agent.domain.common import GeoPoint
from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.tools.poi import TOOL_NAME, PoiCandidate, PoiQuery


SOURCE = "curated-static"


class CuratedPoiProvider:
    """基于内置城市快照的景点 Provider，用于兜底与离线演示。"""

    def fetch(self, query: PoiQuery) -> ToolResult:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        try:
            candidates = [
                PoiCandidate(
                    name=str(entry["name"]),
                    address=str(entry["address"]),
                    category=str(entry["category"]),
                    location=GeoPoint(
                        longitude=float(entry["longitude"]),
                        latitude=float(entry["latitude"]),
                    ),
                    source=SOURCE,
                )
                for entry in pois_for_city(query.city)
            ]
        except (KeyError, TypeError, ValueError) as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message=f"内置景点快照格式异常：{exc}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        if not candidates:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.EMPTY_RESULT,
                message=f"内置景点快照暂未覆盖城市：{query.city}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        if query.keywords:
            candidates = [
                candidate
                for candidate in candidates
                if any(
                    keyword in f"{candidate.name}{candidate.address}{candidate.category}"
                    for keyword in query.keywords
                )
            ]

        selected = candidates[: query.limit]
        if not selected:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.EMPTY_RESULT,
                message=f"内置快照中没有匹配 {query.keywords} 的景点",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        return ToolResult.success(
            tool=TOOL_NAME,
            data=[candidate.model_dump(mode="json") for candidate in selected],
            latency_ms=elapsed_ms(),
            source=SOURCE,
        )
