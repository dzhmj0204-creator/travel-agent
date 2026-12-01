from __future__ import annotations

import time

from travel_agent.domain.tools import ToolErrorCode, ToolResult
from travel_agent.tools.registry import ToolCall, ToolRegistry


def _ok(params: dict) -> ToolResult:
    return ToolResult.success(tool="ok", data=params, source="test")


def _boom(params: dict) -> ToolResult:
    raise RuntimeError("boom")


def _slow(params: dict) -> ToolResult:
    time.sleep(0.5)
    return ToolResult.success(tool="slow", data=params, source="test")


def test_register_get_names_and_run() -> None:
    registry = ToolRegistry()
    registry.register("ok", _ok)

    assert registry.get("ok") is _ok
    assert registry.names() == ["ok"]
    assert registry.get("missing") is None

    result = registry.run("ok", {"value": 1})
    assert result.ok is True
    assert result.data == {"value": 1}


def test_unregistered_tool_returns_unsupported() -> None:
    registry = ToolRegistry()
    result = registry.run("missing", {})

    assert result.ok is False
    assert result.error_code == ToolErrorCode.UNSUPPORTED


def test_tool_exception_is_wrapped_as_unknown() -> None:
    registry = ToolRegistry()
    registry.register("boom", _boom)

    result = registry.run("boom", {})

    assert result.ok is False
    assert result.error_code == ToolErrorCode.UNKNOWN
    assert "RuntimeError" in (result.message or "")


def test_run_many_isolates_failure_and_timeout() -> None:
    registry = ToolRegistry()
    registry.register("ok", _ok)
    registry.register("boom", _boom)
    registry.register("slow", _slow)

    calls = [
        ToolCall(call_id="c1", name="ok", params={"index": 1}),
        ToolCall(call_id="c2", name="boom"),
        ToolCall(call_id="c4", name="missing"),
        ToolCall(call_id="c3", name="slow"),
        ToolCall(call_id="c5", name="ok", params={"index": 5}),
    ]
    results = registry.run_many(calls, max_workers=5, timeout_seconds=0.05)

    assert list(results) == ["c1", "c2", "c4", "c3", "c5"]
    assert results["c1"].ok is True
    assert results["c1"].data == {"index": 1}
    assert results["c2"].error_code == ToolErrorCode.UNKNOWN
    assert results["c4"].error_code == ToolErrorCode.UNSUPPORTED
    assert results["c3"].error_code == ToolErrorCode.TIMEOUT
    assert results["c5"].ok is True
    assert results["c5"].data == {"index": 5}


def test_run_many_empty_returns_empty_mapping() -> None:
    registry = ToolRegistry()

    assert registry.run_many([]) == {}
