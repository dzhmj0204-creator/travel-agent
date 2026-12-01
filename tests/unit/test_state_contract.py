import json

from travel_agent.graph.state import create_initial_state


def test_initial_state_contains_contract_keys() -> None:
    state = create_initial_state("去杭州玩三天")

    assert state["tool_results"] == {}
    assert state["itinerary"] is None
    assert state["plan"] is None
    assert state["plan_version"] == 0
    assert state["summary"] is None


def test_state_is_json_serializable() -> None:
    state = create_initial_state("去杭州玩三天")

    payload = json.dumps(state, ensure_ascii=False)

    assert "去杭州玩三天" in payload
    assert json.loads(payload)["tool_results"] == {}
