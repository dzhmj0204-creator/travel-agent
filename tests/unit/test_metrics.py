from __future__ import annotations

import json

import pytest

from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.observability import MetricStatus, RunMetrics


def test_successful_node_records_duration() -> None:
    metrics = RunMetrics()

    with metrics.node("extract_request") as record:
        record.metadata["attempt"] = 1

    assert len(metrics.nodes) == 1
    node = metrics.nodes[0]
    assert node.node == "extract_request"
    assert node.status is MetricStatus.OK
    assert node.duration_ms >= 0
    assert node.metadata == {"attempt": 1}


def test_failed_node_is_recorded_and_reraised() -> None:
    metrics = RunMetrics()

    with pytest.raises(ValueError, match="boom"):
        with metrics.node("validate_request"):
            raise ValueError("boom")

    node = metrics.nodes[0]
    assert node.status is MetricStatus.ERROR
    assert node.error is not None
    assert "ValueError" in node.error


def test_tool_result_attaches_to_current_node() -> None:
    metrics = RunMetrics()
    success = ToolResult.success(
        tool="weather", data=[], latency_ms=12, source="open-meteo"
    )
    failure = ToolResult.failure(
        tool="poi",
        error_code=ToolErrorCode.TIMEOUT,
        message="超时",
        latency_ms=1000,
    )

    with metrics.node("query_tools"):
        metrics.record_tool(success)
        metrics.record_tool(failure)

    assert metrics.nodes[0].tool_calls == ["weather", "poi"]
    assert [tool.ok for tool in metrics.tools] == [True, False]
    assert metrics.tools[1].error_code == "timeout"


def test_token_usage_accumulates_within_node() -> None:
    metrics = RunMetrics()

    with metrics.node("generate_plan"):
        metrics.record_tokens(prompt_tokens=100, completion_tokens=40)
        metrics.record_tokens(
            prompt_tokens=10, completion_tokens=5, total_tokens=20
        )

    node = metrics.nodes[0]
    assert node.prompt_tokens == 110
    assert node.completion_tokens == 45
    assert node.total_tokens == 160
    assert metrics.total_tokens == 160


def test_record_tokens_outside_node_is_rejected() -> None:
    metrics = RunMetrics()

    with pytest.raises(RuntimeError, match="node"):
        metrics.record_tokens(prompt_tokens=1, completion_tokens=1)


def test_metrics_are_json_serializable() -> None:
    metrics = RunMetrics()

    with metrics.node("finalize"):
        metrics.record_tool(
            ToolResult.success(tool="route", data={"km": 3}, latency_ms=5)
        )
        metrics.record_tokens(prompt_tokens=2, completion_tokens=3)

    payload = json.loads(metrics.to_json())
    assert payload["nodes"][0]["node"] == "finalize"
    assert payload["total_duration_ms"] >= 0
    assert payload["total_tokens"] == 5
    assert payload["tools"][0]["tool"] == "route"
    json.dumps(payload, ensure_ascii=False)
