from __future__ import annotations

import pytest

from tests.support.providers import (
    FakeLLM,
    poi_provider,
    route_provider,
    weather_provider,
)
from travel_agent.services.llm import LLMClient, LLMTransportError
from travel_agent.tools.poi import PoiProvider, PoiQuery
from travel_agent.tools.route import RouteProvider, RouteQuery
from travel_agent.tools.weather import WeatherProvider, WeatherQuery


def test_fake_llm_returns_scripted_payload_and_records_calls() -> None:
    llm = FakeLLM.returning({"city": "杭州"})

    result = llm.generate_json(
        system_prompt="system",
        user_prompt="user",
        json_schema={"type": "object"},
    )

    assert result == {"city": "杭州"}
    assert isinstance(llm, LLMClient)
    assert llm.calls[0]["user_prompt"] == "user"


def test_fake_llm_can_raise_scripted_error() -> None:
    llm = FakeLLM([LLMTransportError("连不上"), {"ok": True}])

    with pytest.raises(LLMTransportError):
        llm.generate_json(
            system_prompt="s", user_prompt="u", json_schema={"type": "object"}
        )
    assert llm.generate_json(
        system_prompt="s", user_prompt="u", json_schema={"type": "object"}
    ) == {"ok": True}


def test_tool_providers_satisfy_protocols() -> None:
    weather = weather_provider()
    poi = poi_provider()
    route = route_provider()

    assert isinstance(weather, WeatherProvider)
    assert isinstance(poi, PoiProvider)
    assert isinstance(route, RouteProvider)

    weather_result = weather.fetch(
        WeatherQuery(
            city="杭州",
            start_date="2026-12-02",
            end_date="2026-12-04",
        )
    )
    assert weather_result.ok
    assert len(weather_result.data) == 3

    poi_result = poi.fetch(PoiQuery(city="杭州", keywords=["西湖"]))
    assert poi_result.ok
    assert poi_result.data[0]["name"] == "西湖"

    route_result = route.estimate(
        RouteQuery(
            origin={"longitude": 120.15, "latitude": 30.24},
            destination={"longitude": 120.10, "latitude": 30.24},
        )
    )
    assert route_result.ok
    assert route_result.data["minutes"] == 18
