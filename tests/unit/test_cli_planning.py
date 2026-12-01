from __future__ import annotations

from tests.support.plan_cases import itinerary
from tests.support.providers import FakeLLM
from travel_agent.cli import _exit_code, _plan_output, _public_output, run
from travel_agent.observability.metrics import RunMetrics


REQUEST = {
    "city": "杭州",
    "start_date": "2026-12-02",
    "days": 3,
    "budget_yuan": 2000,
    "preferences": ["自然风景"],
    "pace": "relaxed",
    "notes": [],
}


def test_parse_only_output_shape_is_unchanged() -> None:
    state = {
        "status": "ready",
        "request": REQUEST,
        "missing_fields": [],
        "clarification": None,
        "errors": [],
        "trace": ["extract_request", "validate_request", "finalize_request"],
    }

    output = _public_output(state)

    assert set(output) == {
        "status",
        "request",
        "missing_fields",
        "clarification",
        "errors",
        "trace",
    }


def test_plan_output_exposes_plan_and_metrics() -> None:
    metrics = RunMetrics()
    state = {
        "status": "ready",
        "request": REQUEST,
        "missing_fields": [],
        "clarification": None,
        "errors": [],
        "trace": ["query_tools"],
        "plan_status": "planned",
        "plan": itinerary(),
        "warnings": [],
        "issues": [],
        "tool_results": {
            "weather": {
                "ok": True,
                "error_code": None,
                "message": None,
                "latency_ms": 12,
                "source": "open-meteo",
            }
        },
    }

    output = _plan_output(state, metrics)

    assert output["plan_status"] == "planned"
    assert output["plan"]["city"] == "杭州"
    assert output["tools"]["weather"]["source"] == "open-meteo"
    assert output["metrics"]["run_id"] == metrics.run_id


def test_exit_codes() -> None:
    assert _exit_code({"status": "ready"}, planning=False) == 0
    assert _exit_code({"status": "needs_clarification"}, planning=True) == 2
    assert _exit_code({"status": "failed"}, planning=True) == 1
    assert _exit_code(
        {"status": "ready", "plan_status": "planned"}, planning=True
    ) == 0
    assert _exit_code(
        {"status": "ready", "plan_status": "degraded"}, planning=True
    ) == 0
    assert _exit_code(
        {"status": "ready", "plan_status": "failed"}, planning=True
    ) == 1


def test_parse_only_run_still_uses_request_graph() -> None:
    llm = FakeLLM.returning(REQUEST)

    state = run(
        "12月2日去杭州三天，预算两千",
        llm=llm,
        max_attempts=2,
    )

    assert state["status"] == "ready"
    assert state["trace"] == [
        "extract_request",
        "validate_request",
        "finalize_request",
    ]
