from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from threading import Lock
from typing import Any

from pydantic import BaseModel, Field

from travel_agent.domain.tools import ToolErrorCode, ToolResult


class ToolCall(BaseModel):
    """一次待执行的工具调用。"""

    call_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


class ToolRegistry:
    """工具注册与并发执行入口，所有执行路径都不向调用方抛异常。"""

    def __init__(self) -> None:
        self._tools: dict[str, Callable[[dict[str, Any]], ToolResult]] = {}
        self._lock = Lock()

    def register(
        self, name: str, fn: Callable[[dict[str, Any]], ToolResult]
    ) -> None:
        with self._lock:
            self._tools[name] = fn

    def get(self, name: str) -> Callable[[dict[str, Any]], ToolResult] | None:
        with self._lock:
            return self._tools.get(name)

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._tools)

    def run(self, name: str, params: dict[str, Any]) -> ToolResult:
        fn = self.get(name)
        if fn is None:
            return ToolResult.failure(
                tool=name,
                error_code=ToolErrorCode.UNSUPPORTED,
                message=f"未注册的工具：{name}",
            )

        try:
            result = fn(params)
        except Exception as exc:
            return ToolResult.failure(
                tool=name,
                error_code=ToolErrorCode.UNKNOWN,
                message=f"工具执行异常：{type(exc).__name__}: {exc}",
            )

        if not isinstance(result, ToolResult):
            return ToolResult.failure(
                tool=name,
                error_code=ToolErrorCode.UNKNOWN,
                message="工具返回了非 ToolResult 对象",
            )
        return result

    def run_many(
        self,
        calls: list[ToolCall],
        max_workers: int = 4,
        timeout_seconds: float = 15.0,
    ) -> dict[str, ToolResult]:
        results: dict[str, ToolResult] = {}
        if not calls:
            return results

        executor: ThreadPoolExecutor | None = None
        try:
            executor = ThreadPoolExecutor(
                max_workers=max_workers,
                thread_name_prefix="travel-tool",
            )
            futures = [
                executor.submit(self.run, call.name, call.params)
                for call in calls
            ]
            for call, future in zip(calls, futures, strict=True):
                started = time.perf_counter()
                try:
                    results[call.call_id] = future.result(
                        timeout=timeout_seconds
                    )
                except FuturesTimeoutError:
                    future.cancel()
                    results[call.call_id] = ToolResult.failure(
                        tool=call.name,
                        error_code=ToolErrorCode.TIMEOUT,
                        message=(
                            f"工具 {call.name} 执行超过 "
                            f"{timeout_seconds} 秒"
                        ),
                        latency_ms=int(
                            (time.perf_counter() - started) * 1000
                        ),
                    )
                except Exception as exc:
                    results[call.call_id] = ToolResult.failure(
                        tool=call.name,
                        error_code=ToolErrorCode.UNKNOWN,
                        message=(
                            f"工具并发执行异常：{type(exc).__name__}: {exc}"
                        ),
                        latency_ms=int(
                            (time.perf_counter() - started) * 1000
                        ),
                    )
        except Exception as exc:
            for call in calls:
                results.setdefault(
                    call.call_id,
                    ToolResult.failure(
                        tool=call.name,
                        error_code=ToolErrorCode.UNKNOWN,
                        message=(
                            f"工具并发调度异常：{type(exc).__name__}: {exc}"
                        ),
                    ),
                )
        finally:
            if executor is not None:
                executor.shutdown(wait=False, cancel_futures=True)

        return results
