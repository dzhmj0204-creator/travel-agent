from __future__ import annotations

from datetime import date
from typing import Any

from tests.support.plan_cases import itinerary, trip_plan
from tests.support.providers import FakeLLM, poi_provider, weather_provider
from travel_agent.domain.budget import compute_budget
from travel_agent.domain.plan import ItineraryDraft
from travel_agent.graph.builder import build_trip_graph
from travel_agent.graph.state import create_initial_state
from travel_agent.tools.poi import PoiQuery
from travel_agent.tools.weather import WeatherQuery


REQUEST = {
    "city": "杭州",
    "start_date": "2026-12-02",
    "days": 3,
    "budget_yuan": 2000,
    "preferences": ["自然风景"],
    "pace": "relaxed",
    "notes": [],
}


def _tool_results() -> dict[str, Any]:
    weather = weather_provider()
    poi = poi_provider()
    return {
        "weather": weather.fetch(
            WeatherQuery(
                city="杭州",
                start_date=date(2026, 12, 2),
                end_date=date(2026, 12, 4),
            )
        ).model_dump(mode="json"),
        "poi": poi.fetch(PoiQuery(city="杭州")).model_dump(mode="json"),
    }


def _followup_state(text: str) -> dict[str, Any]:
    state = create_initial_state(text)
    state.update(
        {
            "mode": "followup",
            "status": "ready",
            "request": dict(REQUEST),
            "previous_plan": trip_plan(),
            "plan": None,
            "plan_version": 1,
            "tool_results": _tool_results(),
            "messages": [
                {"role": "user", "content": "12月2日去杭州三天，预算两千"},
                {"role": "assistant", "content": "已生成 3 天行程。"},
                {"role": "user", "content": text},
            ],
        }
    )
    return state


def _run(
    responses: list[dict[str, Any] | Exception],
    *,
    text: str,
) -> dict[str, Any]:
    graph = build_trip_graph(
        FakeLLM(responses),
        weather=weather_provider(),
        poi=poi_provider(),
        max_attempts=2,
        max_plan_attempts=2,
    )
    return graph.invoke(_followup_state(text))


def test_replan_only_affected_day_and_increments_version() -> None:
    old_plan = trip_plan()
    replacement = itinerary()["days"][1]
    replacement["summary"] = "河坊街慢游"
    replacement["attractions"] = [
        {
            "name": "河坊街",
            "visit_minutes": 90,
            "ticket_yuan": 0,
            "notes": None,
        }
    ]
    replacement["hotel"]["estimated_yuan_per_night"] = 500

    state = _run(
        [
            {"intent": "modify_plan", "reason": "改第 2 天"},
            {
                "scope": "days",
                "affected_days": [1],
                "request_patch": None,
                "reason": "只改第 2 天",
            },
            replacement,
        ],
        text="把第 2 天改轻松一点，换到河坊街",
    )

    assert state["plan_status"] == "planned"
    assert state["changed_days"] == [1]
    assert state["plan_version"] == 2
    assert state["plan"]["plan_id"] == old_plan["plan_id"]
    assert state["plan"]["days"][0] == old_plan["days"][0]
    assert state["plan"]["days"][2] == old_plan["days"][2]
    assert state["plan"]["days"][1]["attractions"][0]["name"] == "河坊街"
    assert state["plan"]["days"][1] != old_plan["days"][1]
    assert state["plan"]["budget"]["total_yuan"] > old_plan["budget"]["total_yuan"]


def test_budget_only_replan_keeps_all_days_and_updates_limit() -> None:
    old_plan = trip_plan()
    state = _run(
        [
            {"intent": "modify_plan", "reason": "只改预算"},
            {
                "scope": "budget",
                "affected_days": [],
                "request_patch": {"budget_yuan": 3000},
                "reason": "只调整预算",
            },
        ],
        text="预算改成 3000 元",
    )

    assert state["plan_status"] == "planned"
    assert state["plan_version"] == 2
    assert state["changed_days"] == []
    assert state["plan"]["days"] == old_plan["days"]
    assert state["plan"]["budget"]["budget_limit_yuan"] == 3000
    assert state["request"]["budget_yuan"] == 3000


def test_full_replan_changes_city_and_keeps_plan_id() -> None:
    chengdu = itinerary(city="成都")
    state = _run(
        [
            {"intent": "modify_plan", "reason": "换城市"},
            {
                "scope": "full",
                "affected_days": [],
                "request_patch": {"city": "成都"},
                "reason": "换目的地",
            },
            chengdu,
        ],
        text="换成去成都吧",
    )

    assert state["plan_status"] == "planned"
    assert state["plan"]["city"] == "成都"
    assert state["plan"]["plan_id"] == trip_plan()["plan_id"]
    assert state["plan_version"] == 2
    assert state["changed_days"] == [0, 1, 2]


def test_failed_replan_preserves_previous_plan() -> None:
    old_plan = trip_plan()
    invalid = {"date": "2026-12-03", "day_index": 1}
    state = _run(
        [
            {"intent": "modify_plan", "reason": "改第 2 天"},
            {
                "scope": "days",
                "affected_days": [1],
                "request_patch": None,
                "reason": "只改第 2 天",
            },
            invalid,
            invalid,
        ],
        text="把第 2 天改一下",
    )

    assert state["plan_status"] == "failed"
    assert state["plan"] == old_plan
    assert state["plan_version"] == 1
    assert state["trace"][-1] == "plan_failed"


def test_question_does_not_change_plan() -> None:
    state = _run(
        [
            {"intent": "question", "reason": "用户在问预算"},
            {"answer": "当前总花费 1590 元，预算 2000 元。"},
        ],
        text="这次一共要花多少钱？",
    )

    assert state["assistant_message"] == "当前总花费 1590 元，预算 2000 元。"
    assert state["plan"] is None
    assert state["plan_version"] == 1
    assert state["trace"][-1] == "answer_question"


def test_replan_budget_matches_recomputed_draft() -> None:
    replacement = itinerary()["days"][1]
    replacement["hotel"]["estimated_yuan_per_night"] = 500
    state = _run(
        [
            {"intent": "modify_plan", "reason": "改第 2 天"},
            {
                "scope": "days",
                "affected_days": [1],
                "request_patch": None,
                "reason": "只改第 2 天",
            },
            replacement,
        ],
        text="把第 2 天住宿换好一点",
    )

    draft = ItineraryDraft.model_validate(
        {
            "city": state["plan"]["city"],
            "start_date": state["plan"]["start_date"],
            "days": state["plan"]["days"],
            "overall_suggestions": state["plan"]["overall_suggestions"],
        }
    )
    expected = compute_budget(draft, 2000)
    assert state["plan"]["budget"] == expected.model_dump(mode="json")
