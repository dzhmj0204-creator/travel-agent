from __future__ import annotations

from collections.abc import Callable
from typing import Any

from travel_agent.graph.state import TripState
from travel_agent.observability.metrics import RunMetrics


def instrument_node(
    name: str,
    node: Callable[[TripState], dict[str, Any]],
    metrics: RunMetrics | None,
) -> Callable[[TripState], dict[str, Any]]:
    """用指标上下文包裹节点；未提供指标时原样返回。"""
    if metrics is None:
        return node

    def wrapped(state: TripState) -> dict[str, Any]:
        with metrics.node(name):
            return node(state)

    return wrapped
