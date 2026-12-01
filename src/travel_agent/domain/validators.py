from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from travel_agent.domain.plan import DayPlan, ItineraryDraft, TripPlan
from travel_agent.domain.request import TravelRequest

IssueLevel = Literal["error", "warning"]

MAX_ATTRACTIONS_PER_DAY = 4
MAX_MINUTES_PER_DAY = 720

_REQUIRED_MEALS: tuple[str, ...] = ("lunch", "dinner")
_MEAL_LABELS: dict[str, str] = {
    "breakfast": "早餐",
    "lunch": "午餐",
    "dinner": "晚餐",
    "snack": "点心",
}


class Issue(BaseModel):
    """单条行程校验结果，field_path 指向可定位的字段路径。"""

    model_config = ConfigDict(extra="forbid")

    level: IssueLevel
    code: str
    field_path: str
    message: str


def validate_itinerary(
    draft: ItineraryDraft,
    request: TravelRequest,
) -> list[Issue]:
    """按需求逐条校验行程骨架，返回按字段顺序排列的问题列表。"""
    issues: list[Issue] = []

    if draft.city != request.city:
        issues.append(
            Issue(
                level="error",
                code="E_CITY_MISMATCH",
                field_path="city",
                message=f"行程城市为「{draft.city}」，与需求城市「{request.city}」不一致",
            )
        )

    if len(draft.days) != request.days:
        issues.append(
            Issue(
                level="error",
                code="E_DAYS_MISMATCH",
                field_path="days",
                message=f"行程共 {len(draft.days)} 天，与需求的 {request.days} 天不一致",
            )
        )

    if draft.start_date != request.start_date:
        issues.append(
            Issue(
                level="error",
                code="E_START_DATE_MISMATCH",
                field_path="start_date",
                message=(
                    f"行程出发日期为 {draft.start_date}，"
                    f"与需求的 {request.start_date} 不一致"
                ),
            )
        )

    for day_index, day in enumerate(draft.days):
        issues.extend(_validate_day(day, day_index))

    return issues


def validate_plan(plan: TripPlan, request: TravelRequest) -> list[Issue]:
    """在行程校验基础上追加预算校验。"""
    issues = validate_itinerary(plan, request)

    if not plan.budget.within_budget:
        issues.append(
            Issue(
                level="error",
                code="E_OVER_BUDGET",
                field_path="budget.total_yuan",
                message=(
                    f"总花费 {plan.budget.total_yuan} 元，"
                    f"超出预算 {plan.budget.over_by_yuan} 元"
                ),
            )
        )

    return issues


def has_errors(issues: list[Issue]) -> bool:
    """判断问题列表中是否存在阻断级错误。"""
    return any(issue.level == "error" for issue in issues)


def _validate_day(day: DayPlan, day_index: int) -> list[Issue]:
    """校验单天行程，field_path 统一以 days[day_index] 为前缀。"""
    issues: list[Issue] = []

    if not day.attractions:
        issues.append(
            Issue(
                level="error",
                code="E_DAY_EMPTY",
                field_path=f"days[{day_index}].attractions",
                message=f"第 {day_index + 1} 天没有任何景点安排",
            )
        )

    if len(day.attractions) > MAX_ATTRACTIONS_PER_DAY:
        issues.append(
            Issue(
                level="error",
                code="E_DAY_TOO_PACKED",
                field_path=f"days[{day_index}].attractions",
                message=(
                    f"第 {day_index + 1} 天安排了 {len(day.attractions)} 个景点，"
                    f"超过上限 {MAX_ATTRACTIONS_PER_DAY} 个"
                ),
            )
        )

    total_minutes = sum(
        attraction.visit_minutes for attraction in day.attractions
    ) + sum(leg.minutes for leg in day.transport)
    if total_minutes > MAX_MINUTES_PER_DAY:
        issues.append(
            Issue(
                level="error",
                code="E_DAY_OVERLOADED",
                field_path=f"days[{day_index}]",
                message=(
                    f"第 {day_index + 1} 天游览加交通共 {total_minutes} 分钟，"
                    f"超过上限 {MAX_MINUTES_PER_DAY} 分钟"
                ),
            )
        )

    for attraction_index, attraction in enumerate(day.attractions):
        if attraction.location is None:
            issues.append(
                Issue(
                    level="warning",
                    code="W_MISSING_LOCATION",
                    field_path=(
                        f"days[{day_index}].attractions[{attraction_index}].location"
                    ),
                    message=f"景点「{attraction.name}」缺少经纬度位置",
                )
            )

    for name in _duplicated_names([attraction.name for attraction in day.attractions]):
        issues.append(
            Issue(
                level="warning",
                code="W_DUPLICATE_ATTRACTION",
                field_path=f"days[{day_index}].attractions",
                message=f"第 {day_index + 1} 天重复安排景点「{name}」",
            )
        )

    present_slots = {meal.slot for meal in day.meals}
    missing_slots = [slot for slot in _REQUIRED_MEALS if slot not in present_slots]
    if missing_slots:
        labels = "、".join(_MEAL_LABELS[slot] for slot in missing_slots)
        issues.append(
            Issue(
                level="warning",
                code="W_NO_MEAL",
                field_path=f"days[{day_index}].meals",
                message=f"第 {day_index + 1} 天缺少{labels}",
            )
        )

    return issues


def _duplicated_names(names: list[str]) -> list[str]:
    """按首次出现顺序返回重复出现的名称，每个名称只记录一次。"""
    seen: set[str] = set()
    duplicated: list[str] = []
    for name in names:
        if name in seen and name not in duplicated:
            duplicated.append(name)
        seen.add(name)
    return duplicated
