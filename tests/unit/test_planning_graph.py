from __future__ import annotations

from typing import Any

from tests.support.plan_cases import attraction, itinerary
from tests.support.providers import FakeLLM, poi_provider, weather_provider
from travel_agent.graph.builder import build_trip_graph
from travel_agent.graph.state import create_initial_state
from travel_agent.observability.metrics import RunMetrics
from travel_agent.tools.poi import StaticPoiProvider


REQUEST = {
    "city": "杭州",
    "start_date": "2026-12-02",
    "days": 3,
    "budget_yuan": 2000,
    "preferences": ["自然风景"],
    "pace": "relaxed",
    "notes": [],
}
TEXT = "12月2日去杭州三天，预算两千，喜欢自然风景，不想太紧凑。"


def _matched_itinerary(*, hotel_yuan: int = 300) -> dict[str, Any]:
    payload = itinerary(hotel_yuan=hotel_yuan)
    for day in payload["days"]:
        day["attractions"] = [attraction("西湖"), attraction("灵隐寺")]
    return payload


def _run(
    responses: list[dict[str, Any] | Exception],
    *,
    text: str = TEXT,
    weather=None,
    poi=None,
    metrics: RunMetrics | None = None,
) -> tuple[dict[str, Any], FakeLLM]:
    llm = FakeLLM(responses)
    graph = build_trip_graph(
        llm,
        weather=weather or weather_provider(),
        poi=poi or poi_provider(),
        max_attempts=2,
        max_plan_attempts=2,
        metrics=metrics,
    )
    return graph.invoke(create_initial_state(text)), llm


def test_full_graph_produces_plan() -> None:
    metrics = RunMetrics()
    state, llm = _run([REQUEST, _matched_itinerary()], metrics=metrics)

    assert state["status"] == "ready"
    assert state["plan_status"] == "planned"
    assert state["plan"]["city"] == "杭州"
    assert len(state["plan"]["days"]) == 3
    assert state["plan"]["budget"]["total_yuan"] == 1590
    assert state["trace"] == [
        "extract_request",
        "validate_request",
        "query_tools",
        "generate_itinerary",
        "enrich_itinerary",
        "validate_itinerary",
        "finalize_plan",
    ]
    assert len(llm.calls) == 2
    assert [node.node for node in metrics.nodes] == state["trace"]
    assert [tool.tool for tool in metrics.tools] == ["weather", "poi"]


def test_clarification_path_does_not_call_tools() -> None:
    weather = weather_provider()
    poi = poi_provider()
    state, llm = _run(
        [{**REQUEST, "start_date": None}],
        weather=weather,
        poi=poi,
    )

    assert state["status"] == "needs_clarification"
    assert state["plan_status"] == "not_started"
    assert weather.calls == []
    assert poi.calls == []
    assert len(llm.calls) == 1
    assert state["trace"][-1] == "ask_clarification"


def test_over_budget_is_retried_once() -> None:
    state, llm = _run(
        [REQUEST, _matched_itinerary(hotel_yuan=1000), _matched_itinerary()]
    )

    assert state["plan_status"] == "planned"
    assert state["plan"]["budget"]["within_budget"] is True
    assert state["plan_attempt"] == 2
    assert len(llm.calls) == 3
    assert "E_OVER_BUDGET" in llm.calls[2]["user_prompt"]


def test_over_budget_twice_returns_degraded_plan() -> None:
    state, _ = _run(
        [REQUEST, _matched_itinerary(hotel_yuan=1000), _matched_itinerary(hotel_yuan=1000)]
    )

    assert state["plan_status"] == "degraded"
    assert state["plan"] is not None
    assert state["plan"]["budget"]["over_by_yuan"] > 0
    assert any("超出预算" in warning for warning in state["warnings"])


def test_incomplete_plan_is_retried_with_feedback() -> None:
    incomplete = _matched_itinerary()
    incomplete["days"][0]["meals"] = []
    incomplete["days"][0]["hotel"] = None

    state, llm = _run([REQUEST, incomplete, _matched_itinerary()])

    assert state["plan_status"] == "planned"
    assert state["plan_attempt"] == 2
    assert "E_PLAN_INCOMPLETE" in llm.calls[2]["user_prompt"]


def test_poi_failure_still_produces_degraded_plan() -> None:
    state, _ = _run(
        [REQUEST, _matched_itinerary()],
        poi=StaticPoiProvider([]),
    )

    assert state["plan_status"] == "degraded"
    assert state["plan"] is not None
    assert any("景点数据不可用" in warning for warning in state["warnings"])
    assert not state["tool_results"]["poi"]["ok"]


def test_two_schema_failures_end_in_plan_failed() -> None:
    state, llm = _run([REQUEST, {"city": "杭州"}, {"city": "杭州"}])

    assert state["plan_status"] == "failed"
    assert state["plan"] is None
    assert state["plan_attempt"] == 2
    assert len(llm.calls) == 3
    assert state["trace"][-1] == "plan_failed"
