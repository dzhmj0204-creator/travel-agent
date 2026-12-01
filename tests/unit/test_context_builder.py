from __future__ import annotations

import pytest

from travel_agent.services.context import (
    ContextBuilder,
    count_tokens,
    estimate_tokens,
    keyword_overlap,
)


def test_sections_follow_fixed_order() -> None:
    builder = ContextBuilder(max_tokens=3000, reserve_ratio=0.0)

    bundle = builder.build(
        task="杭州三天美食之旅",
        system_instructions="遵守旅行规划规则",
        summary="目的地杭州，计划三天",
        profile_notes=["不吃辣"],
        recent_messages=[
            {"role": "user", "content": "我想去杭州吃美食"},
            {"role": "assistant", "content": "好的，我来规划"},
        ],
        evidence=["西湖附近有不少本地餐厅"],
    )

    titles = [
        "[Role & Policies]",
        "[Task]",
        "[Constraints]",
        "[Context]",
        "[Evidence]",
        "[Output]",
    ]
    positions = [bundle.text.index(title) for title in titles]

    assert positions == sorted(positions)
    assert "user: 我想去杭州吃美食" in bundle.text
    assert "assistant: 好的，我来规划" in bundle.text
    assert "不吃辣" in bundle.text
    assert bundle.dropped_items == 0
    assert bundle.used_tokens == estimate_tokens(bundle.text)


def test_hard_sections_survive_over_budget() -> None:
    long_text = "西湖美食与历史文化" * 40
    builder = ContextBuilder(max_tokens=10, reserve_ratio=0.0)

    bundle = builder.build(
        task=long_text,
        system_instructions=long_text,
        summary=long_text,
        profile_notes=[long_text],
    )

    assert long_text in bundle.text
    assert "摘要：" in bundle.text
    assert bundle.used_tokens > 10


def test_low_score_evidence_is_dropped_and_counted() -> None:
    builder = ContextBuilder(max_tokens=50, reserve_ratio=0.0)
    evidence = [
        "无关填充" * 20,
        "杭州美食推荐" * 3,
        "西湖美食地图" * 3,
    ]

    bundle = builder.build(task="杭州美食", evidence=evidence)
    included = [item for item in evidence if item in bundle.text]

    assert bundle.dropped_items >= 1
    assert bundle.dropped_items == 2
    assert evidence[0] not in bundle.text
    assert bundle.dropped_items == len(evidence) - len(included)


def test_invalid_weights_and_reserve_ratio_are_rejected() -> None:
    with pytest.raises(ValueError):
        ContextBuilder(relevance_weight=0.6, recency_weight=0.5)
    with pytest.raises(ValueError):
        ContextBuilder(reserve_ratio=-0.1)
    with pytest.raises(ValueError):
        ContextBuilder(reserve_ratio=1.1)


def test_boundary_reserve_ratio_is_accepted() -> None:
    assert ContextBuilder(reserve_ratio=0.0).reserve_ratio == 0.0
    assert ContextBuilder(reserve_ratio=1.0).reserve_ratio == 1.0


def test_estimate_tokens_handles_chinese_and_english() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("   ") == 0
    assert estimate_tokens("你好世界") == 4
    assert estimate_tokens("hello world") == 3
    assert estimate_tokens("你好 world") == 4
    assert count_tokens("你好世界") == 4


def test_keyword_overlap_returns_zero_for_empty_sets() -> None:
    assert keyword_overlap("", "杭州美食") == 0.0
    assert keyword_overlap("杭州美食", "") == 0.0
    assert keyword_overlap("杭州美食", "杭州美食") == 1.0
    assert keyword_overlap("好", "好") == 0.0
