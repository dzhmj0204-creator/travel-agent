from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from travel_agent.evaluation.types import CheckResult, TurnObservation
from travel_agent.graph.nodes.planning import PACE_LIMITS


def check(name: str, condition: bool, detail: str = "") -> CheckResult:
    return CheckResult(name=name, passed=bool(condition), detail=detail)


def check_outcome(turn: TurnObservation, expected: str) -> CheckResult:
    return check(
        f"第 {turn.index + 1} 轮结果应为 {expected}",
        turn.outcome == expected,
        f"实际 outcome={turn.outcome}, trip_status={turn.trip_status}",
    )


def check_plan_matches_request(turn: TurnObservation) -> list[CheckResult]:
    request = turn.request or {}
    plan = turn.plan or {}
    days = plan.get("days") or []
    return [
        check(
            "行程城市与需求一致",
            plan.get("city") == request.get("city"),
            f"plan={plan.get('city')}, request={request.get('city')}",
        ),
        check(
            "行程出发日期与需求一致",
            str(plan.get("start_date")) == str(request.get("start_date")),
            f"plan={plan.get('start_date')}, request={request.get('start_date')}",
        ),
        check(
            "行程天数与需求一致",
            len(days) == request.get("days"),
            f"plan_days={len(days)}, request_days={request.get('days')}",
        ),
    ]


def check_structure(turn: TurnObservation) -> list[CheckResult]:
    plan = turn.plan or {}
    request = turn.request or {}
    days = plan.get("days") or []
    results: list[CheckResult] = []
    start_raw = plan.get("start_date")
    try:
        start = date.fromisoformat(str(start_raw))
    except ValueError:
        start = None

    for index, day in enumerate(days):
        attractions = day.get("attractions") or []
        slots = {meal.get("slot") for meal in day.get("meals") or []}
        results.append(
            check(
                f"第 {index + 1} 天景点数量为 1-4",
                1 <= len(attractions) <= 4,
                f"实际 {len(attractions)} 个",
            )
        )
        results.append(
            check(
                f"第 {index + 1} 天含午餐和晚餐",
                {"lunch", "dinner"} <= slots,
                f"餐食={sorted(slots)}",
            )
        )
        if index < len(days) - 1:
            results.append(
                check(
                    f"第 {index + 1} 天含住宿",
                    day.get("hotel") is not None,
                    "非最后一天必须安排住宿",
                )
            )
        results.append(
            check(
                f"第 {index + 1} 天 day_index 正确",
                day.get("day_index") == index,
                f"实际 {day.get('day_index')}",
            )
        )
        if start is not None:
            expected_date = (start + timedelta(days=index)).isoformat()
            results.append(
                check(
                    f"第 {index + 1} 天日期连续",
                    str(day.get("date")) == expected_date,
                    f"预期 {expected_date}, 实际 {day.get('date')}",
                )
            )
        total_minutes = sum(
            int(item.get("visit_minutes") or 0) for item in attractions
        ) + sum(
            int(leg.get("minutes") or 0) for leg in day.get("transport") or []
        )
        pace = request.get("pace") or "normal"
        limit = PACE_LIMITS.get(pace, PACE_LIMITS["normal"])[1]
        results.append(
            check(
                f"第 {index + 1} 天时长未超过 {limit} 分钟",
                total_minutes <= limit,
                f"实际 {total_minutes} 分钟",
            )
        )
    return results


def check_budget(
    turn: TurnObservation,
    *,
    within: bool | None = None,
) -> list[CheckResult]:
    plan = turn.plan or {}
    budget = plan.get("budget") or {}
    components = (
        int(budget.get("attractions_yuan") or 0)
        + int(budget.get("meals_yuan") or 0)
        + int(budget.get("hotels_yuan") or 0)
        + int(budget.get("transport_yuan") or 0)
    )
    total = int(budget.get("total_yuan") or 0)
    limit = int(budget.get("budget_limit_yuan") or 0)
    over = max(0, total - limit)
    results = [
        check(
            "预算分项之和等于总额",
            components == total,
            f"分项 {components}, 总额 {total}",
        ),
        check(
            "预算上限与需求一致",
            limit == int((turn.request or {}).get("budget_yuan") or 0),
            f"预算={limit}, 需求={(turn.request or {}).get('budget_yuan')}",
        ),
        check(
            "within_budget 标记正确",
            bool(budget.get("within_budget")) == (total <= limit),
            f"within_budget={budget.get('within_budget')}, total={total}, limit={limit}",
        ),
        check(
            "over_by_yuan 计算正确",
            int(budget.get("over_by_yuan") or 0) == over,
            f"over_by={budget.get('over_by_yuan')}, 预期={over}",
        ),
    ]
    if within is not None:
        results.append(
            check(
                f"预算状态应为 {'未超支' if within else '超支'}",
                (total <= limit) is within,
                f"total={total}, limit={limit}",
            )
        )
    return results


def check_evidence(turn: TurnObservation, city: str) -> list[CheckResult]:
    allowed = set(_curated_names(city))
    results: list[CheckResult] = []
    for index, day in enumerate((turn.plan or {}).get("days") or []):
        for attraction in day.get("attractions") or []:
            name = str(attraction.get("name"))
            location = attraction.get("location") or {}
            results.append(
                check(
                    f"第 {index + 1} 天景点「{name}」来自城市证据",
                    name in allowed,
                    f"不在 {city} 内置景点集合中",
                )
            )
            results.append(
                check(
                    f"第 {index + 1} 天景点「{name}」已补齐坐标",
                    bool(location.get("longitude")) and bool(location.get("latitude")),
                    f"location={location or None}",
                )
            )
            results.append(
                check(
                    f"第 {index + 1} 天景点「{name}」已补齐地址",
                    bool(attraction.get("address")),
                    f"address={attraction.get('address')}",
                )
            )
    return results


def check_trace(
    turn: TurnObservation,
    *,
    required: tuple[str, ...] = (),
    absent: tuple[str, ...] = (),
    exact_count: dict[str, int] | None = None,
) -> list[CheckResult]:
    results: list[CheckResult] = []
    for node in required:
        results.append(
            check(
                f"trace 包含 {node}",
                node in turn.trace,
                f"trace={turn.trace}",
            )
        )
    for node in absent:
        results.append(
            check(
                f"trace 不包含 {node}",
                node not in turn.trace,
                f"trace={turn.trace}",
            )
        )
    for node, expected in (exact_count or {}).items():
        actual = turn.trace.count(node)
        results.append(
            check(
                f"trace 中 {node} 执行 {expected} 次",
                actual == expected,
                f"实际 {actual} 次，trace={turn.trace}",
            )
        )
    return results


def check_warning_contains(turn: TurnObservation, text: str) -> CheckResult:
    return check(
        f"警告包含「{text}」",
        any(text in warning for warning in turn.warnings),
        f"warnings={turn.warnings}",
    )


def check_error_contains(turn: TurnObservation, text: str) -> CheckResult:
    return check(
        f"错误包含「{text}」",
        any(text in error for error in turn.errors),
        f"errors={turn.errors}",
    )


def check_unchanged_days(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    indices: tuple[int, ...],
) -> list[CheckResult]:
    before_days = (before or {}).get("days") or []
    after_days = (after or {}).get("days") or []
    results: list[CheckResult] = []
    for index in indices:
        if index >= len(before_days) or index >= len(after_days):
            results.append(
                check(
                    f"第 {index + 1} 天保留",
                    False,
                    f"before_days={len(before_days)}, after_days={len(after_days)}",
                )
            )
            continue
        results.append(
            check(
                f"第 {index + 1} 天逐字段未变化",
                before_days[index] == after_days[index],
                "未受影响天必须完全保留",
            )
        )
    return results


def check_day_changed(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    index: int,
) -> CheckResult:
    before_days = (before or {}).get("days") or []
    after_days = (after or {}).get("days") or []
    changed = (
        index < len(before_days)
        and index < len(after_days)
        and before_days[index] != after_days[index]
    )
    return check(f"第 {index + 1} 天已变化", changed, "重排目标天应产生差异")


def check_changed_days(turn: TurnObservation, expected: list[int]) -> CheckResult:
    return check(
        f"changed_days 应为 {expected}",
        turn.changed_days == expected,
        f"实际 {turn.changed_days}",
    )


def check_plan_version(turn: TurnObservation, expected: int) -> CheckResult:
    return check(
        f"plan_version 应为 {expected}",
        turn.plan_version == expected,
        f"实际 {turn.plan_version}",
    )


def check_last_message_contains(turn: TurnObservation, text: str) -> CheckResult:
    assistant = [
        message for message in turn.messages if message.get("role") == "assistant"
    ]
    content = str(assistant[-1].get("content")) if assistant else ""
    return check(
        f"助手回复包含「{text}」",
        text in content,
        f"最后回复={content!r}",
    )


def check_llm_count(
    calls_by_kind: dict[str, int],
    kind: str,
    expected: int,
) -> CheckResult:
    actual = calls_by_kind.get(kind, 0)
    return check(
        f"{kind} 调用 {expected} 次",
        actual == expected,
        f"实际 {actual} 次",
    )


def _curated_names(city: str) -> list[str]:
    from travel_agent.data.curated_pois import pois_for_city

    return [str(entry["name"]) for entry in pois_for_city(city)]
