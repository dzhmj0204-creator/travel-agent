from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from pydantic import ValidationError

from travel_agent.domain.budget import compute_budget
from travel_agent.domain.plan import DayPlan, ItineraryDraft, TripPlan
from travel_agent.domain.request import TravelRequest
from travel_agent.domain.validators import validate_plan
from travel_agent.graph.nodes.planning import (
    _completeness_issues,
    _render_pois,
    _render_weather,
    _validation_error_summary,
)
from travel_agent.graph.state import TripState
from travel_agent.services.events import NodeEventSink
from travel_agent.services.llm import (
    LLMClient,
    LLMResponseError,
    LLMTransportError,
)


Node = Callable[[TripState], dict[str, Any]]


def _trace(state: TripState, name: str) -> list[str]:
    return [*state.get("trace", []), name]


def _request_from_state(state: TripState) -> TravelRequest | None:
    raw = state.get("request")
    if raw is None:
        return None
    return TravelRequest.model_validate(raw)


def _previous_plan(state: TripState) -> dict[str, Any] | None:
    return state.get("previous_plan") or state.get("plan")


def apply_request_patch(state: TripState) -> dict[str, Any]:
    """把 R2 的需求补丁合并进严格需求，并重置本轮重规划计数。"""

    trace = _trace(state, "apply_request_patch")
    raw_request = state.get("request")
    if raw_request is None:
        return {
            "assistant_message": "当前没有可修改的需求。",
            "scope": {"scope": "unknown", "affected_days": [], "reason": "缺少需求"},
            "trace": trace,
        }

    merged = dict(raw_request)
    patch = state.get("request_patch") or {}
    for key, value in patch.items():
        if value is not None:
            merged[key] = value
    try:
        request = TravelRequest.model_validate(merged)
    except ValidationError as exc:
        return {
            "assistant_message": f"修改后的需求不合法：{_validation_error_summary(exc)}",
            "scope": {
                "scope": "unknown",
                "affected_days": [],
                "reason": "需求补丁不合法",
            },
            "trace": trace,
        }

    previous = _previous_plan(state)
    previous_version = (
        int(previous.get("plan_version", 0)) if previous is not None else 0
    )
    scope_name = (state.get("scope") or {}).get("scope")
    if scope_name == "full":
        changed_days = list(range(request.days))
    elif scope_name == "days":
        changed_days = list(state.get("affected_days") or [])
    else:
        changed_days = []
    return {
        "request": request.model_dump(mode="json"),
        "plan_version": previous_version,
        "plan_attempt": 0,
        "plan_feedback": [],
        "replan_attempt": 0,
        "replan_feedback": [],
        "warnings": [],
        "issues": [],
        "changed_days": changed_days,
        "itinerary": None,
        "assistant_message": None,
        "trace": trace,
    }


def prepare_budget_replan(state: TripState) -> dict[str, Any]:
    """只改预算时复用旧行程骨架，交给校验器重新计算金额。"""

    trace = _trace(state, "prepare_budget_replan")
    previous = _previous_plan(state)
    if previous is None:
        return {
            "plan_status": "failed",
            "errors": [*state.get("errors", []), "缺少可复用的旧行程"],
            "trace": trace,
        }
    try:
        plan = TripPlan.model_validate(previous)
        draft = ItineraryDraft(
            city=plan.city,
            start_date=plan.start_date,
            days=plan.days,
            overall_suggestions=plan.overall_suggestions,
        )
    except ValidationError as exc:
        return {
            "plan_status": "failed",
            "errors": [
                *state.get("errors", []),
                f"旧行程无法复用：{_validation_error_summary(exc)}",
            ],
            "trace": trace,
        }
    return {
        "itinerary": draft.model_dump(mode="json"),
        "changed_days": [],
        "plan_attempt": 0,
        "plan_feedback": [],
        "trace": trace,
    }


def make_replan_days_node(
    llm: LLMClient,
    *,
    max_attempts: int = 2,
    sink: NodeEventSink | None = None,
) -> Node:
    """只重排 affected_days，其余天逐字段保留。"""

    def replan_days(state: TripState) -> dict[str, Any]:
        trace = _trace(state, "replan_days")
        request = _request_from_state(state)
        previous = _previous_plan(state)
        affected = state.get("affected_days") or []
        attempt = state.get("plan_attempt", 0) + 1
        errors = list(state.get("errors", []))
        feedback = list(state.get("plan_feedback", []))

        if request is None or previous is None:
            return {
                "plan_attempt": attempt,
                "plan_status": "failed",
                "itinerary": None,
                "errors": [*errors, "缺少需求或旧行程，无法局部重规划"],
                "trace": trace,
            }
        if not affected:
            return {
                "plan_attempt": attempt,
                "plan_status": "failed",
                "itinerary": None,
                "errors": [*errors, "没有指定要重排的日期"],
                "trace": trace,
            }

        try:
            plan = TripPlan.model_validate(previous)
        except ValidationError as exc:
            return {
                "plan_attempt": attempt,
                "plan_status": "failed",
                "itinerary": None,
                "errors": [
                    *errors,
                    f"旧行程无法读取：{_validation_error_summary(exc)}",
                ],
                "trace": trace,
            }

        valid_days = sorted(
            {index for index in affected if 0 <= index < len(plan.days)}
        )
        if not valid_days:
            return {
                "plan_attempt": attempt,
                "plan_status": "failed",
                "itinerary": None,
                "errors": [*errors, "重排日期索引越界"],
                "trace": trace,
            }

        merged_days = [day.model_copy(deep=True) for day in plan.days]
        schema = _day_generation_schema()
        user_input = state.get("user_input", "").strip()

        for index in valid_days:
            old_day = plan.days[index]
            last_error: str | None = None
            replacement: DayPlan | None = None
            for _ in range(max_attempts):
                retry_block = ""
                if last_error:
                    retry_block = (
                        "\n\n上一次输出未通过校验："
                        f"{last_error}。请修正后只输出符合 Schema 的单日 JSON。"
                    )
                try:
                    raw = llm.generate_json(
                        system_prompt=_day_system_prompt(request, old_day),
                        user_prompt=_day_user_prompt(
                            state,
                            request,
                            old_day,
                            user_input,
                            feedback,
                        )
                        + retry_block,
                        json_schema=schema,
                        on_token=(
                            (lambda delta, node="replan_days": sink.token(node, len(delta)))
                            if sink is not None
                            else None
                        ),
                    )
                    candidate = DayPlan.model_validate(raw)
                    if candidate.date != old_day.date:
                        raise ValueError(
                            f"date 必须保持 {old_day.date.isoformat()}"
                        )
                    if candidate.day_index != index:
                        raise ValueError(f"day_index 必须保持 {index}")
                    replacement = candidate
                    break
                except LLMTransportError as exc:
                    return {
                        "plan_attempt": attempt,
                        "plan_status": "failed",
                        "itinerary": None,
                        "errors": [
                            *errors,
                            f"第 {index + 1} 天重排模型连接失败：{exc}",
                        ],
                        "trace": trace,
                    }
                except (LLMResponseError, ValidationError, ValueError) as exc:
                    last_error = _validation_error_summary(exc)

            if replacement is None:
                message = (
                    f"第 {index + 1} 天连续 {max_attempts} 次未能生成合法安排："
                    f"{last_error}"
                )
                return {
                    "plan_attempt": attempt,
                    "plan_status": "failed",
                    "itinerary": None,
                    "plan_feedback": [message],
                    "errors": [*errors, message],
                    "trace": trace,
                }
            merged_days[index] = replacement

        draft = ItineraryDraft(
            city=plan.city,
            start_date=plan.start_date,
            days=merged_days,
            overall_suggestions=plan.overall_suggestions,
        )
        return {
            "plan_attempt": attempt,
            "itinerary": draft.model_dump(mode="json"),
            "changed_days": valid_days,
            "plan_feedback": [],
            "errors": errors,
            "trace": trace,
        }

    return replan_days


def validate_replan_node(state: TripState) -> dict[str, Any]:
    """对重排后的行程重新计算预算并执行同一套业务校验。"""

    trace = _trace(state, "validate_replan")
    raw_draft = state.get("itinerary")
    request = _request_from_state(state)
    if raw_draft is None or request is None:
        return {
            "plan_status": "failed",
            "errors": [*state.get("errors", []), "重排校验缺少行程或需求"],
            "trace": trace,
        }
    draft = ItineraryDraft.model_validate(raw_draft)
    budget = compute_budget(draft, request.budget_yuan)
    preview = TripPlan(
        plan_id="preview",
        plan_version=state.get("plan_version", 0) + 1,
        budget=budget,
        **draft.model_dump(),
    )
    issues = validate_plan(preview, request)
    issues.extend(_completeness_issues(draft))
    feedback = [
        f"{issue.code}: {issue.message}"
        for issue in issues
        if issue.level == "error"
    ]
    return {
        "issues": [issue.model_dump(mode="json") for issue in issues],
        "budget": budget.model_dump(mode="json"),
        "plan_feedback": feedback,
        "trace": trace,
    }


def _day_generation_schema() -> dict[str, Any]:
    schema = DayPlan.model_json_schema()
    properties = schema.get("properties", {})
    if "attractions" in properties:
        properties["attractions"]["minItems"] = 1
    if "meals" in properties:
        properties["meals"]["minItems"] = 2
    return schema


def _day_system_prompt(request: TravelRequest, old_day: DayPlan) -> str:
    is_last = old_day.day_index == request.days - 1
    hotel_rule = (
        "最后一天 hotel 可以为 null。"
        if is_last
        else "这一天不是最后一天，hotel 必须安排住宿。"
    )
    return f"""你是中文旅行行程的单日重排器。只输出一个 DayPlan JSON 对象。

规则：
1. 只重排这一天，不要输出其他天。
2. date 必须等于 {old_day.date.isoformat()}，day_index 必须等于 {old_day.day_index}。
3. 至少安排 1 个真实存在的景点，最多 4 个；必须安排午餐和晚餐。
4. {hotel_rule}
5. 优先从候选景点中选择，并尽量复制名称、地址、类别和经纬度。
6. 门票、餐饮、住宿、交通给合理整数估价；不确定门票价格时填 0。
7. 游览加交通时长不超过 {720 if request.pace.value == 'packed' else 600} 分钟。
8. 不要输出 from_name 与 to_name 相同的交通段。
9. 必须遵守用户的修改要求；如果与硬性规则冲突，以硬性规则为准。
10. 只输出 JSON，不要输出 Markdown 或解释。"""


def _day_user_prompt(
    state: TripState,
    request: TravelRequest,
    old_day: DayPlan,
    user_input: str,
    feedback: list[str],
) -> str:
    return f"""旅行需求：
{request.model_dump_json()}

需要重排的日期：{old_day.date.isoformat()}（第 {old_day.day_index + 1} 天）

旧的一天安排：
{old_day.model_dump_json()}

用户这次的要求：{user_input}

天气证据：
{_render_weather(state)}

候选景点：
{_render_pois(state)}

上一轮反馈：{feedback or '无'}

请只输出这一天的 DayPlan JSON。"""
