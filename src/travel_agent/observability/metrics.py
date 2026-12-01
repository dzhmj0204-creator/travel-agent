from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from travel_agent.domain.tools import ToolResult


class MetricStatus(StrEnum):
    """节点执行结果的状态分类。"""

    OK = "ok"
    ERROR = "error"


class ToolMetric(BaseModel):
    """一次工具调用的轻量记录。"""

    model_config = ConfigDict(extra="forbid")

    tool: str
    ok: bool
    duration_ms: int = Field(ge=0)
    error_code: str | None = None


class NodeMetric(BaseModel):
    """一个图节点的执行记录，可承载工具与 Token 统计。"""

    model_config = ConfigDict(extra="forbid")

    node: str
    duration_ms: int = Field(default=0, ge=0)
    status: MetricStatus = MetricStatus.OK
    tool_calls: list[str] = Field(default_factory=list)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RunMetrics(BaseModel):
    """一次完整运行的指标容器，输出为纯 JSON。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    nodes: list[NodeMetric] = Field(default_factory=list)
    tools: list[ToolMetric] = Field(default_factory=list)
    _node_stack: list[NodeMetric] = PrivateAttr(default_factory=list)

    @contextmanager
    def node(self, name: str) -> Iterator[NodeMetric]:
        """包裹一次节点执行，异常时仍会记录耗时并继续抛出。"""

        metric = NodeMetric(node=name)
        started = time.perf_counter()
        self._node_stack.append(metric)
        try:
            yield metric
        except Exception as exc:
            metric.status = MetricStatus.ERROR
            metric.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            metric.duration_ms = int((time.perf_counter() - started) * 1000)
            self._node_stack.pop()
            self.nodes.append(metric)

    def record_tool(self, result: ToolResult) -> None:
        """登记一次工具结果，并挂到当前节点上。"""

        self.tools.append(
            ToolMetric(
                tool=result.tool,
                ok=result.ok,
                duration_ms=result.latency_ms,
                error_code=(
                    result.error_code.value if result.error_code is not None else None
                ),
            )
        )
        if self._node_stack:
            self._node_stack[-1].tool_calls.append(result.tool)

    def record_tokens(
        self,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int | None = None,
    ) -> None:
        """累加 Token 用量；未提供总数时按提示与补全之和计算。"""

        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("Token 用量不能为负数")
        resolved_total = (
            prompt_tokens + completion_tokens
            if total_tokens is None
            else total_tokens
        )
        if resolved_total < 0:
            raise ValueError("Token 用量不能为负数")
        if not self._node_stack:
            raise RuntimeError("record_tokens 必须在 node 上下文内调用")

        metric = self._node_stack[-1]
        metric.prompt_tokens += prompt_tokens
        metric.completion_tokens += completion_tokens
        metric.total_tokens += resolved_total

    @property
    def total_tokens(self) -> int:
        return sum(node.total_tokens for node in self.nodes)

    @property
    def total_duration_ms(self) -> int:
        return sum(node.duration_ms for node in self.nodes)

    def to_dict(self) -> dict[str, Any]:
        payload = self.model_dump(mode="json")
        payload["total_duration_ms"] = self.total_duration_ms
        payload["total_tokens"] = self.total_tokens
        return payload

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)
