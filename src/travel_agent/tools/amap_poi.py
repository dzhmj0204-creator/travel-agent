from __future__ import annotations

import time
from typing import Any

import httpx

from travel_agent.domain.common import GeoPoint
from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.tools.curated_poi import CuratedPoiProvider
from travel_agent.tools.poi import TOOL_NAME, PoiCandidate, PoiQuery, PoiProvider


SOURCE = "amap"
AMAP_URL = "https://restapi.amap.com/v3/place/text"
DEFAULT_KEYWORDS = "景点"

INVALID_PARAM_CODES = {
    "10001",
    "10002",
    "10005",
    "10009",
    "10010",
    "10019",
    "10020",
    "10021",
    "10022",
    "10026",
    "10027",
    "10028",
    "10029",
    "10030",
    "10031",
    "10032",
}
QUOTA_CODES = {
    "10003",
    "10004",
    "10011",
    "10012",
    "10013",
    "10033",
    "10034",
    "10035",
    "10036",
    "10037",
    "10038",
    "10039",
    "10040",
    "10041",
}


class AmapPoiProvider:
    """高德开放平台 Web 服务景点检索。"""

    def __init__(
        self,
        *,
        api_key: str,
        timeout_seconds: float = 10.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key.strip()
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

        if not self._api_key:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.INVALID_PARAMS,
                message="未配置 AMAP_API_KEY",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        try:
            response = self._client.get(
                AMAP_URL,
                params={
                    "key": self._api_key,
                    "keywords": " ".join(query.keywords) or DEFAULT_KEYWORDS,
                    "city": query.city,
                    "citylimit": "true",
                    "offset": query.limit,
                    "page": 1,
                    "extensions": "base",
                    "output": "json",
                },
                timeout=self._timeout_seconds,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.TIMEOUT,
                message=f"高德请求超时：{exc!r}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )
        except httpx.HTTPStatusError as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.HTTP_ERROR,
                message=f"高德返回 HTTP {exc.response.status_code}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )
        except httpx.RequestError as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.HTTP_ERROR,
                message=f"高德网络请求失败：{exc!r}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        try:
            payload = response.json()
        except ValueError:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message="高德返回内容不是 JSON",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        if not isinstance(payload, dict):
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message="高德 JSON 顶层不是对象",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        if str(payload.get("status")) != "1":
            return self._provider_error(payload, elapsed_ms())

        try:
            candidates = self._parse_candidates(payload)
        except (KeyError, TypeError, ValueError) as exc:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.UNKNOWN,
                message=f"高德景点字段解析失败：{exc}",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        if not candidates:
            return ToolResult.failure(
                tool=TOOL_NAME,
                error_code=ToolErrorCode.EMPTY_RESULT,
                message=f"高德未找到 {query.city} 的景点",
                latency_ms=elapsed_ms(),
                source=SOURCE,
            )

        return ToolResult.success(
            tool=TOOL_NAME,
            data=[candidate.model_dump(mode="json") for candidate in candidates],
            latency_ms=elapsed_ms(),
            source=SOURCE,
        )

    def _provider_error(
        self,
        payload: dict[str, Any],
        latency_ms: int,
    ) -> ToolResult:
        infocode = str(payload.get("infocode", ""))
        info = str(payload.get("info", "未知错误"))
        if infocode in INVALID_PARAM_CODES:
            code = ToolErrorCode.INVALID_PARAMS
        elif infocode in QUOTA_CODES:
            code = ToolErrorCode.HTTP_ERROR
        else:
            code = ToolErrorCode.UNKNOWN
        return ToolResult.failure(
            tool=TOOL_NAME,
            error_code=code,
            message=f"高德错误 {infocode}：{info}",
            latency_ms=latency_ms,
            source=SOURCE,
        )

    @staticmethod
    def _parse_candidates(payload: dict[str, Any]) -> list[PoiCandidate]:
        raw_pois = payload.get("pois") or []
        if not isinstance(raw_pois, list):
            raise ValueError("pois 不是数组")

        candidates: list[PoiCandidate] = []
        for item in raw_pois:
            if not isinstance(item, dict):
                raise ValueError("pois 条目不是对象")
            name = str(item["name"]).strip()
            longitude_text, latitude_text = str(item["location"]).split(",", maxsplit=1)
            address = _text(item.get("address"))
            category = _text(item.get("type")).split(";", maxsplit=1)[0] or None
            candidates.append(
                PoiCandidate(
                    name=name,
                    address=address or None,
                    category=category,
                    location=GeoPoint(
                        longitude=float(longitude_text),
                        latitude=float(latitude_text),
                    ),
                    source=SOURCE,
                )
            )
        return candidates


class FallbackPoiProvider:
    """主景点源失败时自动回退到内置快照。"""

    def __init__(
        self,
        *,
        primary: PoiProvider,
        fallback: PoiProvider,
    ) -> None:
        self._primary = primary
        self._fallback = fallback

    def close(self) -> None:
        for provider in (self._primary, self._fallback):
            close = getattr(provider, "close", None)
            if callable(close):
                close()

    def fetch(self, query: PoiQuery) -> ToolResult:
        primary = self._primary.fetch(query)
        if primary.ok:
            return primary

        fallback = self._fallback.fetch(query)
        if not fallback.ok:
            return primary
        return ToolResult.success(
            tool=fallback.tool,
            data=fallback.data,
            latency_ms=primary.latency_ms + fallback.latency_ms,
            source=fallback.source,
            message=(
                f"高德不可用（{primary.error_code}），"
                "已回退内置景点快照"
            ),
        )


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "".join(str(item) for item in value).strip()
    if value is None:
        return ""
    return str(value).strip()


def build_poi_provider(api_key: str | None) -> PoiProvider:
    """有 Key 时走高德并保留快照兜底，无 Key 时直接使用快照。"""
    fallback = CuratedPoiProvider()
    if api_key and api_key.strip():
        return FallbackPoiProvider(
            primary=AmapPoiProvider(api_key=api_key),
            fallback=fallback,
        )
    return fallback
