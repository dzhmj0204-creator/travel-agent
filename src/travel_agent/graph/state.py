from __future__ import annotations

from typing import Any, Literal, TypedDict


RequestStatus = Literal["ready", "needs_clarification", "failed"]
PlanStatus = Literal["not_started", "planned", "degraded", "failed"]


class TripState(TypedDict, total=False):
    """LangGraph 在节点之间传递的可序列化状态。"""

    user_input: str
    draft: dict[str, Any] | None
    request: dict[str, Any] | None
    tool_results: dict[str, dict[str, Any]]
    itinerary: dict[str, Any] | None
    plan: dict[str, Any] | None
    plan_version: int
    plan_status: PlanStatus
    plan_attempt: int
    plan_feedback: list[str]
    issues: list[dict[str, Any]]
    budget: dict[str, Any] | None
    warnings: list[str]
    summary: str | None
    missing_fields: list[str]
    clarification: str | None
    status: RequestStatus
    errors: list[str]
    trace: list[str]


def create_initial_state(user_input: str) -> TripState:
    return {
        "user_input": user_input,
        "draft": None,
        "request": None,
        "tool_results": {},
        "itinerary": None,
        "plan": None,
        "plan_version": 0,
        "plan_status": "not_started",
        "plan_attempt": 0,
        "plan_feedback": [],
        "issues": [],
        "budget": None,
        "warnings": [],
        "summary": None,
        "missing_fields": [],
        "clarification": None,
        "errors": [],
        "trace": [],
    }
