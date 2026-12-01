from __future__ import annotations

from travel_agent.domain.conversation import ScopeDecision
from travel_agent.domain.conversation import RequestPatch
from travel_agent.domain.request import TravelRequest
from travel_agent.graph.nodes.route import _filter_unchanged_patch, _normalize_scope


def test_explicit_day_overrides_model_full_scope() -> None:
    decision = ScopeDecision(
        scope="full",
        affected_days=[],
        reason="模型误判为整单重排",
    )

    normalized = _normalize_scope(
        decision,
        day_count=3,
        user_input="把第2天改轻松一点，少走路",
    )

    assert normalized.scope == "days"
    assert normalized.affected_days == [1]


def test_global_style_change_keeps_full_scope() -> None:
    decision = ScopeDecision(scope="full", affected_days=[], reason="整体换风格")

    normalized = _normalize_scope(
        decision,
        day_count=3,
        user_input="整体换一种更文艺的风格",
    )

    assert normalized.scope == "full"
    assert normalized.affected_days == [0, 1, 2]


def test_budget_only_request_is_normalized_to_budget_scope() -> None:
    decision = ScopeDecision(
        scope="days",
        affected_days=[0, 1, 2],
        request_patch={"budget_yuan": 3000},
        reason="模型误判为按天重排",
    )

    normalized = _normalize_scope(
        decision,
        day_count=3,
        user_input="预算改成 3000 元",
    )

    assert normalized.scope == "budget"
    assert normalized.affected_days == []


def test_unchanged_patch_fields_are_removed_before_scope_normalization() -> None:
    request = TravelRequest(
        city="杭州",
        start_date="2026-12-02",
        days=3,
        budget_yuan=2000,
        preferences=["自然风景"],
        pace="relaxed",
    )
    patch = RequestPatch(
        days=3,
        preferences=["自然风景"],
        pace="relaxed",
    )

    assert _filter_unchanged_patch(patch, request) is None
