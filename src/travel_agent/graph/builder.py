from __future__ import annotations

from typing import Literal

from langgraph.graph import END, START, StateGraph

from travel_agent.graph.nodes.request import (
    ask_clarification,
    finalize_request,
    make_extract_request_node,
    mark_failed,
    validate_request,
)
from travel_agent.graph.state import TripState
from travel_agent.services.llm import LLMClient


def route_after_validation(
    state: TripState,
) -> Literal["clarify", "ready", "failed"]:
    status = state.get("status")
    if status == "ready":
        return "ready"
    if status == "failed":
        return "failed"
    return "clarify"


def build_trip_graph(llm: LLMClient, *, max_attempts: int = 2):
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
