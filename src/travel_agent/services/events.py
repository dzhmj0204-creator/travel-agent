from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class SseEvent:
    """一条可直接编码为 SSE 的记录。"""

    id: int
    event: str
    data: dict[str, Any]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_sse(self) -> str:
        payload = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
        return f"id: {self.id}\nevent: {self.event}\ndata: {payload}\n\n"


class EventChannel:
    """单个运行的事件缓冲与订阅中心，线程安全。"""

    def __init__(self, *, buffer_size: int = 500) -> None:
        self._buffer: deque[SseEvent] = deque(maxlen=buffer_size)
        self._next_id = 1
        self._condition = threading.Condition()
        self._closed = False
        self._subscribers = 0
        self._created_at = time.monotonic()

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    @property
    def subscriber_count(self) -> int:
        with self._condition:
            return self._subscribers

    @property
    def age_seconds(self) -> float:
        return time.monotonic() - self._created_at

    def publish(self, event: str, data: dict[str, Any]) -> SseEvent:
        with self._condition:
            record = SseEvent(id=self._next_id, event=event, data=data)
            self._next_id += 1
            self._buffer.append(record)
            self._condition.notify_all()
            return record

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def subscribe(self) -> None:
        with self._condition:
            self._subscribers += 1

    def unsubscribe(self) -> None:
        with self._condition:
            if self._subscribers > 0:
                self._subscribers -= 1
            self._condition.notify_all()

    def wait_after(
        self,
        last_id: int,
        timeout_seconds: float,
    ) -> tuple[list[SseEvent], bool]:
        """等待并返回 last_id 之后的事件；超时返回空列表。"""

        deadline = time.monotonic() + timeout_seconds
        with self._condition:
            while True:
                pending = [event for event in self._buffer if event.id > last_id]
                if pending or self._closed:
                    return pending, self._closed
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return [], False
                self._condition.wait(timeout=remaining)


class EventChannelRegistry:
    """运行事件通道注册表；完成的通道保留一段时间供重连回放。"""

    def __init__(
        self,
        *,
        buffer_size: int = 500,
        retain_seconds: float = 600.0,
    ) -> None:
        self._buffer_size = buffer_size
        self._retain_seconds = retain_seconds
        self._channels: dict[str, EventChannel] = {}
        self._lock = threading.Lock()

    def create(self, run_id: str) -> EventChannel:
        self._prune()
        channel = EventChannel(buffer_size=self._buffer_size)
        with self._lock:
            self._channels[run_id] = channel
        return channel

    def get(self, run_id: str) -> EventChannel | None:
        with self._lock:
            return self._channels.get(run_id)

    def discard(self, run_id: str) -> None:
        with self._lock:
            self._channels.pop(run_id, None)

    def _prune(self) -> None:
        stale = [
            run_id
            for run_id, channel in self._channels.items()
            if channel.closed and channel.age_seconds > self._retain_seconds
        ]
        if not stale:
            return
        with self._lock:
            for run_id in stale:
                self._channels.pop(run_id, None)


class NodeEventSink(Protocol):
    """图节点与模型进度事件的发布接口。"""

    def node_start(self, node: str) -> None: ...

    def node_end(self, node: str, status: str, duration_ms: int) -> None: ...

    def token(self, node: str, chars: int) -> None: ...


class ChannelEventSink:
    """把节点事件写入通道，并对 token 进度做节流。"""

    def __init__(
        self,
        channel: EventChannel,
        *,
        token_bucket: int = 40,
        token_interval_seconds: float = 0.15,
    ) -> None:
        self.channel = channel
        self.token_bucket = max(1, token_bucket)
        self.token_interval_seconds = token_interval_seconds
        self._totals: dict[str, int] = {}
        self._pending: dict[str, int] = {}
        self._last_emit: dict[str, float] = {}

    def node_start(self, node: str) -> None:
        self.channel.publish(
            "node_start",
            {"node": node, "at": datetime.now(UTC).isoformat()},
        )

    def node_end(self, node: str, status: str, duration_ms: int) -> None:
        self.flush_tokens(node)
        self.channel.publish(
            "node_end",
            {
                "node": node,
                "status": status,
                "duration_ms": duration_ms,
                "at": datetime.now(UTC).isoformat(),
            },
        )

    def token(self, node: str, chars: int) -> None:
        if chars <= 0:
            return
        self._totals[node] = self._totals.get(node, 0) + chars
        self._pending[node] = self._pending.get(node, 0) + chars
        now = time.monotonic()
        last = self._last_emit.get(node, 0.0)
        if (
            self._pending[node] < self.token_bucket
            and now - last < self.token_interval_seconds
        ):
            return
        self._emit(node)
        self._last_emit[node] = now

    def flush_tokens(self, node: str) -> None:
        if self._pending.get(node, 0) > 0:
            self._emit(node)
            self._last_emit[node] = time.monotonic()

    def _emit(self, node: str) -> None:
        pending = self._pending.get(node, 0)
        if pending <= 0:
            return
        self._pending[node] = 0
        self.channel.publish(
            "token",
            {
                "node": node,
                "chars": pending,
                "total_chars": self._totals.get(node, 0),
            },
        )
