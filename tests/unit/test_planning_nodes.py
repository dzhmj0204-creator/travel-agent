from __future__ import annotations

from datetime import date
from typing import Any

from tests.support.plan_cases import attraction, itinerary
from tests.support.providers import (
    FakeLLM,
    poi_provider,
    weather_provider,
)
from travel_agent.domain.request import TravelRequest
from travel_agent.graph.nodes.planning import (
    enrich_itinerary,
    finalize_plan,
    make_generate_itinerary_node,
    make_query_tools_node,
    mark_plan_failed,
    validate_itinerary_node,
)
from travel_agent.graph.state import create_initial_state
from travel_agent.services.llm import LLMTransportError
from travel_agent.tools.poi import PoiQuery, StaticPoiProvider
from travel_agent.tools.weather import WeatherQuery


def _request(**overrides: Any) -> TravelRequest:
    values: dict[str, Any] = {
        "city": "杭州",
        "start_date": date(2026, 12, 2),
        "days": 3,
        "budget_yuan": 2000,
        "preferences": ["自然风景"],
        "pace": "relaxed",
        "notes": [],
    }
    values.update(overrides)
    return TravelRequest(**values)


def _state(**overrides: Any) -> dict[str, Any]:
    state = create_initial_state("我想去杭州旅游三天，预算2000元")
    state["status"] = "ready"
    state["request"] = _request().model_dump(mode="json")
    state.update(overrides)
    return state


def test_query_tools_stores_both_results() -> None:
    weather = weather_provider()
    poi = poi_provider()
    node = make_query_tools_node(weather=weather, poi=poi)

    update = node(_state())

    assert set(update["tool_results"]) == {"weather", "poi"}
    assert update["tool_results"]["weather"]["ok"]
    assert update["tool_results"]["poi"]["ok"]
    assert update["warnings"] == []
    assert weather.calls[0].city == "杭州"
    assert weather.calls[0].end_date == date(2026, 12, 4)
    assert poi.calls[0].limit == 6


def test_query_tools_keeps_weather_when_poi_fails() -> None:
    poi = StaticPoiProvider([])
    node = make_query_tools_node(weather=weather_provider(), poi=poi)

    update = node(_state())

    assert update["tool_results"]["weather"]["ok"]
    assert not update["tool_results"]["poi"]["ok"]
    assert any("景点数据不可用" in warning for warning in update["warnings"])


def test_generate_itinerary_returns_draft() -> None:
    payload = itinerary()
    llm = FakeLLM.returning(payload)
    node = make_generate_itinerary_node(llm, max_attempts=2)

    update = node(
        _state(
            tool_results={
                "weather": weather_provider()
                .fetch(
                    WeatherQuery(
                        city="杭州",
                        start_date=date(2026, 12, 2),
                        end_date=date(2026, 12, 4),
                    )
                )
                .model_dump(mode="json"),
                "poi": poi_provider()
                .fetch(PoiQuery(city="杭州"))
                .model_dump(mode="json"),
            }
        )
    )

    assert update["plan_attempt"] == 1
    assert update["itinerary"]["city"] == "杭州"
    assert len(update["itinerary"]["days"]) == 3
    assert "西湖" in llm.calls[0]["user_prompt"]
    assert "2026-12-02" in llm.calls[0]["user_prompt"]
    assert "天气证据" in llm.calls[0]["user_prompt"]


def test_generation_schema_enforces_minimum_arrays() -> None:
    llm = FakeLLM.returning(itinerary())
    node = make_generate_itinerary_node(llm, max_attempts=2)

    node(_state())

    day_schema = llm.calls[0]["json_schema"]["$defs"]["DayPlan"]["properties"]
    assert day_schema["attractions"]["minItems"] == 1
    assert day_schema["meals"]["minItems"] == 2


def test_generate_itinerary_records_schema_error() -> None:
    llm = FakeLLM.returning({"city": "杭州"})
    node = make_generate_itinerary_node(llm, max_attempts=2)

    update = node(_state())

    assert update["plan_attempt"] == 1
    assert update["itinerary"] is None
    assert update["plan_feedback"]
    assert "plan_status" not in update


def test_generate_itinerary_fails_after_last_attempt() -> None:
    llm = FakeLLM.returning({"city": "杭州"})
    node = make_generate_itinerary_node(llm, max_attempts=1)

    update = node(_state())

    assert update["plan_status"] == "failed"
    assert "连续 1 次" in update["errors"][-1]


def test_generate_itinerary_transport_error_is_not_retried() -> None:
    llm = FakeLLM([LLMTransportError("connection refused")])
    node = make_generate_itinerary_node(llm, max_attempts=2)

    update = node(_state())

    assert update["plan_status"] == "failed"
    assert "连接失败" in update["errors"][-1]
    assert len(llm.calls) == 1


def test_enrich_itinerary_fills_missing_location() -> None:
    payload = itinerary(attractions_per_day=1)
    poi_result = poi_provider().fetch(PoiQuery(city="杭州"))

    update = enrich_itinerary(
        _state(
            itinerary=payload,
            tool_results={"poi": poi_result.model_dump(mode="json")},
        )
    )

    first = update["itinerary"]["days"][0]["attractions"][0]
    assert first["name"] == "西湖"
    assert first["location"] is not None
    assert first["location"]["longitude"] == 120.15


def test_enrich_itinerary_does_not_overwrite_existing_location() -> None:
    payload = itinerary(attractions_per_day=1)
    payload["days"][0]["attractions"][0] = attraction(
        "西湖",
        location={"longitude": 1.0, "latitude": 2.0},
    )
    poi_result = poi_provider().fetch(PoiQuery(city="杭州"))

    update = enrich_itinerary(
        _state(
            itinerary=payload,
            tool_results={"poi": poi_result.model_dump(mode="json")},
        )
    )

    location = update["itinerary"]["days"][0]["attractions"][0]["location"]
    assert location == {"longitude": 1.0, "latitude": 2.0}


def test_enrich_itinerary_warns_for_unmatched_attraction() -> None:
    payload = itinerary(attractions_per_day=1)
    payload["days"][0]["attractions"][0] = attraction("不存在的景点")
    poi_result = poi_provider().fetch(PoiQuery(city="杭州"))

    update = enrich_itinerary(
        _state(
            itinerary=payload,
            tool_results={"poi": poi_result.model_dump(mode="json")},
        )
    )

    assert any("未在景点证据中匹配" in warning for warning in update["warnings"])


def test_validate_itinerary_computes_budget() -> None:
    update = validate_itinerary_node(_state(itinerary=itinerary()))

    assert update["budget"]["total_yuan"] == 1590
    assert update["budget"]["within_budget"] is True
    assert not [
        issue for issue in update["issues"] if issue["level"] == "error"
    ]


def test_validate_itinerary_flags_over_budget() -> None:
    update = validate_itinerary_node(
        _state(itinerary=itinerary(hotel_yuan=1000))
    )

    codes = {issue["code"] for issue in update["issues"]}
    assert "E_OVER_BUDGET" in codes
    assert update["budget"]["within_budget"] is False
    assert update["budget"]["over_by_yuan"] > 0


def test_validate_itinerary_flags_too_many_attractions() -> None:
    update = validate_itinerary_node(
        _state(itinerary=itinerary(attractions_per_day=5))
    )

    codes = {issue["code"] for issue in update["issues"]}
    assert "E_DAY_TOO_PACKED" in codes


def test_validate_itinerary_flags_missing_meals_and_hotel() -> None:
    payload = itinerary()
    payload["days"][0]["meals"] = []
    payload["days"][0]["hotel"] = None

    update = validate_itinerary_node(_state(itinerary=payload))

    issues = [issue for issue in update["issues"] if issue["code"] == "E_PLAN_INCOMPLETE"]
    assert len(issues) == 1
    assert "午餐" in issues[0]["message"]
    assert "住宿" in issues[0]["message"]


def test_finalize_plan_builds_trip_plan() -> None:
    validated = validate_itinerary_node(_state(itinerary=itinerary()))
    state = _state(
        itinerary=itinerary(),
        budget=validated["budget"],
        issues=[],
    )

    update = finalize_plan(state)

    assert update["plan_status"] == "planned"
    assert update["plan"]["plan_id"]
    assert update["plan"]["plan_version"] == 1
    assert update["plan"]["budget"]["total_yuan"] == 1590


def test_finalize_plan_marks_degraded_for_warnings() -> None:
    validated = validate_itinerary_node(
        _state(itinerary=itinerary(hotel_yuan=1000))
    )
    state = _state(
        itinerary=itinerary(hotel_yuan=1000),
        budget=validated["budget"],
        issues=validated["issues"],
    )

    update = finalize_plan(state)

    assert update["plan_status"] == "degraded"
    assert any("超出预算" in warning for warning in update["warnings"])
    assert update["plan"]["budget"]["within_budget"] is False


def test_mark_plan_failed_sets_status() -> None:
    update = mark_plan_failed(_state(errors=["boom"]))

    assert update["plan_status"] == "failed"
    assert update["plan"] is None
    assert update["errors"] == ["boom"]
