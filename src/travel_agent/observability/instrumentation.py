from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from travel_agent.graph.state import TripState
from travel_agent.observability.metrics import RunMetrics
from travel_agent.services.events import NodeEventSink


def instrument_node(
    name: str,
    node: Callable[[TripState], dict[str, Any]],
    metrics: RunMetrics | None,
    sink: NodeEventSink | None = None,
) -> Callable[[TripState], dict[str, Any]]:
    """用指标与事件上下文包裹节点。"""
    if metrics is None and sink is None:
        return node

    def wrapped(state: TripState) -> dict[str, Any]:
        started = time.perf_counter()
        failed = False
        if sink is not None:
            sink.node_start(name)
        try:
            if metrics is None:
                return node(state)
            with metrics.node(name):
                return node(state)
        except Exception:
            failed = True
            raise
        finally:
            if sink is not None:
                sink.node_end(
                    name,
                    "error" if failed else "ok",
                    int((time.perf_counter() - started) * 1000),
                )

    return wrapped
