from __future__ import annotations

import time
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from travel_agent.domain.common import GeoPoint
from travel_agent.domain.tools import ToolErrorCode, ToolResult


TOOL_NAME = "poi"
SOURCE = "nominatim"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "travel-agent-learning/0.1 (educational project)"
DEFAULT_KEYWORDS = ["景点"]


class PoiQuery(BaseModel):
    """兴趣点检索条件。"""

    model_config = ConfigDict(extra="forbid")

    city: str = Field(min_length=1)
    keywords: list[str] = Field(default_factory=list)
    limit: int = Field(default=5, ge=1, le=10)


class PoiCandidate(BaseModel):
    """标准化的兴趣点候选。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    address: str | None = None
    location: GeoPoint | None = None
    category: str | None = None
    source: str


@runtime_checkable
class PoiProvider(Protocol):
    def fetch(self, query: PoiQuery) -> ToolResult:
        """永不抛异常，始终返回 ToolResult。"""


class NominatimPoiProvider:
    """使用 Nominatim 搜索兴趣点，每个关键词发起一次请求。"""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch(self, query: PoiQuery) -> ToolResult:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        keywords = query.keywords or list(DEFAULT_KEYWORDS)
        merged: dict[str, PoiCandidate] = {}
        try:
            for keyword in keywords:
                for item in self._search(keyword, query):
                    candidate = self._parse_candidate(item)
                    merged.setdefault(candidate.name, candidate)
        except _UpstreamError as exc:
            return exc.to_result(elapsed_ms())
        except Exception as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message=f"解析兴趣点失败：{exc}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        candidates = list(merged.values())[: query.limit]
        if not candidates:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.EMPTY_RESULT,
                message=f"未找到与 {keywords} 相关的兴趣点",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        return ToolResult.success(
            tool=TOOL_NAME,
            data=[candidate.model_dump(mode="json") for candidate in candidates],
            latency_ms=elapsed_ms(),
            source=SOURCE,
        )

    def _search(self, keyword: str, query: PoiQuery) -> list[Any]:
        try:
            response = self._client.get(
                NOMINATIM_URL,
                params={
                    "q": f"{keyword} {query.city}",
                    "format": "jsonv2",
                    "limit": query.limit,
                    "accept-language": "zh-CN",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=self._timeout_seconds,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise _UpstreamError(
                ToolErrorCode.TIMEOUT, f"请求超时：{exc!r}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            message = f"上游返回 HTTP {status}"
            if status == 429:
                message = "上游返回 HTTP 429，触发了 Nominatim 限流"
            raise _UpstreamError(ToolErrorCode.HTTP_ERROR, message) from exc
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

        if not isinstance(payload, list):
            raise _UpstreamError(
                ToolErrorCode.UNKNOWN, "上游 JSON 顶层不是数组"
            )
        return payload

    @staticmethod
    def _parse_candidate(item: Any) -> PoiCandidate:
        if not isinstance(item, dict):
            raise _UpstreamError(
                ToolErrorCode.UNKNOWN, "兴趣点条目不是 JSON 对象"
            )

        try:
            display_name = str(item["display_name"]).strip()
            category = str(item["type"]).strip()
            latitude = float(item["lat"])
            longitude = float(item["lon"])
        except (KeyError, TypeError, ValueError) as exc:
            raise _UpstreamError(
                ToolErrorCode.UNKNOWN, f"兴趣点字段缺失或格式异常：{exc}"
            ) from exc

        if not display_name:
            raise _UpstreamError(
                ToolErrorCode.UNKNOWN, "兴趣点缺少 display_name"
            )
        if not category:
            raise _UpstreamError(ToolErrorCode.UNKNOWN, "兴趣点缺少 type")

        raw_name = item.get("name")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not name:
            name = display_name.split(",", maxsplit=1)[0].strip()
        if not name:
            raise _UpstreamError(ToolErrorCode.UNKNOWN, "兴趣点缺少名称")

        try:
            location = GeoPoint(longitude=longitude, latitude=latitude)
        except ValueError as exc:
            raise _UpstreamError(
                ToolErrorCode.UNKNOWN, f"经纬度非法：{exc}"
            ) from exc

        return PoiCandidate(
            name=name,
            address=display_name,
            location=location,
            category=category,
            source=SOURCE,
        )


class StaticPoiProvider:
    """基于内存候选的兴趣点检索，用于测试与离线演示。"""

    def __init__(self, candidates: list[PoiCandidate]) -> None:
        self._candidates = list(candidates)
        self.calls: list[PoiQuery] = []

    def fetch(self, query: PoiQuery) -> ToolResult:
        started = time.perf_counter()
        self.calls.append(query)
        try:
            keywords = [keyword for keyword in query.keywords if keyword]
            if keywords:
                matched = [
                    candidate
                    for candidate in self._candidates
                    if self._matches(candidate, keywords)
                ]
            else:
                matched = list(self._candidates)
            selected = matched[: query.limit]
        except Exception as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message=f"检索兴趣点失败：{exc}",
                latency_ms=int((time.perf_counter() - started) * 1000),
                source="static",
            )

        if not selected:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.EMPTY_RESULT,
                message=f"未找到与 {query.keywords} 相关的兴趣点",
                latency_ms=int((time.perf_counter() - started) * 1000),
                source="static",
            )

        return ToolResult.success(
            tool=TOOL_NAME,
            data=[candidate.model_dump(mode="json") for candidate in selected],
            latency_ms=int((time.perf_counter() - started) * 1000),
            source="static",
        )

    @staticmethod
    def _matches(candidate: PoiCandidate, keywords: list[str]) -> bool:
        searchable = " ".join(
            value
            for value in (
                candidate.name,
                candidate.address,
                candidate.category,
            )
            if value
        )
        return any(keyword in searchable for keyword in keywords)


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
