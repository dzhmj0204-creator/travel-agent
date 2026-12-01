from __future__ import annotations

from typing import Any, Literal

from langgraph.graph import END, START, StateGraph

from travel_agent.graph.nodes.planning import (
    enrich_itinerary,
    finalize_plan,
    make_generate_itinerary_node,
    make_query_tools_node,
    mark_plan_failed,
    validate_itinerary_node,
)
from travel_agent.graph.nodes.request import (
    ask_clarification,
    finalize_request,
    make_extract_request_node,
    mark_failed,
    validate_request,
)
from travel_agent.graph.state import TripState
from travel_agent.observability.instrumentation import instrument_node
from travel_agent.observability.metrics import RunMetrics
from travel_agent.services.llm import LLMClient
from travel_agent.tools.poi import PoiProvider
from travel_agent.tools.weather import WeatherProvider


def route_after_validation(
    state: TripState,
) -> Literal["clarify", "ready", "failed"]:
    status = state.get("status")
    if status == "ready":
        return "ready"
    if status == "failed":
        return "failed"
    return "clarify"


def route_after_generation(
    state: TripState,
) -> Literal["retry", "enrich", "failed"]:
    if state.get("plan_status") == "failed":
        return "failed"
    if state.get("itinerary") is not None:
        return "enrich"
    return "retry"


def make_route_after_plan_validation(
    max_attempts: int,
):
    def route_after_plan_validation(
        state: TripState,
    ) -> Literal["retry", "finalize", "failed"]:
        issues = state.get("issues", [])
        blocking = any(
            issue.get("level") == "error"
            and issue.get("code") != "E_OVER_BUDGET"
            for issue in issues
        )
        over_budget = any(
            issue.get("code") == "E_OVER_BUDGET" for issue in issues
        )
        if (blocking or over_budget) and state.get("plan_attempt", 0) < max_attempts:
            return "retry"
        if blocking:
            return "failed"
        return "finalize"

    return route_after_plan_validation


def build_request_graph(llm: LLMClient, *, max_attempts: int = 2):
    graph = StateGraph(TripState)
    graph.add_node(
        "extract_request",
        make_extract_request_node(llm, max_attempts=max_attempts),
    )
    graph.add_node("validate_request", validate_request)
    graph.add_node("ask_clarification", ask_clarification)
    graph.add_node("finalize_request", finalize_request)
    graph.add_node("failed", mark_failed)

    graph.add_edge(START, "extract_request")
    graph.add_edge("extract_request", "validate_request")
    graph.add_conditional_edges(
        "validate_request",
        route_after_validation,
        {
            "clarify": "ask_clarification",
            "ready": "finalize_request",
            "failed": "failed",
        },
    )
    graph.add_edge("ask_clarification", END)
    graph.add_edge("finalize_request", END)
    graph.add_edge("failed", END)
    return graph.compile()


def build_trip_graph(
    llm: LLMClient,
    *,
    weather: WeatherProvider,
    poi: PoiProvider,
    max_attempts: int = 2,
    max_plan_attempts: int = 2,
    metrics: RunMetrics | None = None,
):
    graph = StateGraph(TripState)
    nodes: dict[str, Any] = {
        "extract_request": make_extract_request_node(
            llm, max_attempts=max_attempts
        ),
        "validate_request": validate_request,
        "ask_clarification": ask_clarification,
        "failed": mark_failed,
        "query_tools": make_query_tools_node(
            weather=weather, poi=poi, metrics=metrics
        ),
        "generate_itinerary": make_generate_itinerary_node(
            llm, max_attempts=max_plan_attempts
        ),
        "enrich_itinerary": enrich_itinerary,
        "validate_itinerary": validate_itinerary_node,
        "finalize_plan": finalize_plan,
        "plan_failed": mark_plan_failed,
    }
    for name, node in nodes.items():
        graph.add_node(name, instrument_node(name, node, metrics))

    graph.add_edge(START, "extract_request")
    graph.add_edge("extract_request", "validate_request")
    graph.add_conditional_edges(
        "validate_request",
        route_after_validation,
        {
            "clarify": "ask_clarification",
            "ready": "query_tools",
            "failed": "failed",
        },
    )
    graph.add_edge("ask_clarification", END)
    graph.add_edge("failed", END)
    graph.add_edge("query_tools", "generate_itinerary")
    graph.add_conditional_edges(
        "generate_itinerary",
        route_after_generation,
        {
            "retry": "generate_itinerary",
            "enrich": "enrich_itinerary",
            "failed": "plan_failed",
        },
    )
    graph.add_edge("enrich_itinerary", "validate_itinerary")
    graph.add_conditional_edges(
        "validate_itinerary",
        make_route_after_plan_validation(max_plan_attempts),
        {
            "retry": "generate_itinerary",
            "finalize": "finalize_plan",
            "failed": "plan_failed",
        },
    )
    graph.add_edge("finalize_plan", END)
    graph.add_edge("plan_failed", END)
    return graph.compile()
