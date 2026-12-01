from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from travel_agent.domain.conversation import (
    AnswerPayload,
    IntentDecision,
    RequestPatch,
    ScopeDecision,
)
from travel_agent.domain.plan import TripPlan
from travel_agent.domain.request import TravelRequest
from travel_agent.graph.state import TripState
from travel_agent.services.llm import (
    LLMClient,
    LLMResponseError,
    LLMTransportError,
)


Node = Callable[[TripState], dict[str, Any]]


def _trace(state: TripState, name: str) -> list[str]:
    return [*state.get("trace", []), name]


def _render_messages(messages: list[dict[str, Any]], limit: int = 8) -> str:
    lines: list[str] = []
    for message in messages[-limit:]:
        role = "用户" if message.get("role") == "user" else "助手"
        lines.append(f"{role}: {message.get('content', '')}")
    return "\n".join(lines) or "无"


def _request_from_state(state: TripState) -> TravelRequest | None:
    raw = state.get("request")
    if raw is None:
        return None
    return TravelRequest.model_validate(raw)


def _plan_from_state(state: TripState) -> dict[str, Any] | None:
    return state.get("previous_plan") or state.get("plan")


def _plan_summary(plan: dict[str, Any] | None) -> str:
    if not plan:
        return "当前没有行程"
    try:
        parsed = TripPlan.model_validate(plan)
    except ValidationError:
        return "当前行程结构不可读"
    lines = [
        f"城市：{parsed.city}，出发：{parsed.start_date}，共 {len(parsed.days)} 天，"
        f"预算 {parsed.budget.budget_limit_yuan} 元，总花费 {parsed.budget.total_yuan} 元"
    ]
    for index, day in enumerate(parsed.days):
        attractions = "、".join(item.name for item in day.attractions) or "无景点"
        lines.append(
            f"第 {index + 1} 天（{day.date}）：{attractions}；"
            f"住宿：{day.hotel.name if day.hotel else '无'}"
        )
    return "\n".join(lines)


def make_classify_intent_node(
    llm: LLMClient,
    *,
    max_attempts: int = 1,
) -> Node:
    """判断用户这轮是在新建、修改、追问还是补充澄清。"""

    def classify_intent(state: TripState) -> dict[str, Any]:
        trace = _trace(state, "classify_intent")
        plan = _plan_from_state(state)
        request = _request_from_state(state)
        system_prompt = """你是旅行助手的对话意图路由器。只输出 JSON 对象。

可选意图：
- modify_plan：用户想修改已有行程，包括日期、预算、某一天安排、景点、节奏、偏好。
- question：用户在询问行程相关信息，例如天气、预算、为什么这样安排、某天有什么。
- new_trip：用户明确要新建另一个行程、换一个目的地重新规划，或与当前行程无关的新需求。
- clarification_answer：用户只是补充上一轮缺失字段，且当前还没有完整行程。
- unknown：无法判断，不要猜测。

判断依据必须来自用户这句话和当前行程。只输出 {"intent": "...", "reason": "..."}。"""
        user_prompt = (
            f"当前需求：\n{request.model_dump_json() if request else '无'}\n\n"
            f"当前行程：\n{_plan_summary(plan)}\n\n"
            f"最近对话：\n{_render_messages(state.get('messages', []))}\n\n"
            f"用户这句话：{state.get('user_input', '')}\n\n"
            f"上一次修改反馈：{state.get('replan_feedback', [])}"
        )

        try:
            raw = llm.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_schema=IntentDecision.model_json_schema(),
            )
            decision = IntentDecision.model_validate(raw)
        except LLMTransportError as exc:
            return {
                "intent": IntentDecision(
                    intent="unknown",
                    reason=f"模型连接失败：{exc}",
                ).model_dump(mode="json"),
                "assistant_message": "我暂时无法判断这句话的意图，请直接说“改第几天”或“问什么”。",
                "trace": trace,
            }
        except (LLMResponseError, ValidationError, ValueError):
            return {
                "intent": IntentDecision(
                    intent="unknown",
                    reason="模型没有返回合法意图",
                ).model_dump(mode="json"),
                "assistant_message": "我没能判断这句话的意图，请直接说“改第几天”或“问什么”。",
                "trace": trace,
            }

        return {
            "intent": decision.model_dump(mode="json"),
            "assistant_message": None,
            "trace": trace,
        }

    return classify_intent


def make_analyze_scope_node(
    llm: LLMClient,
    *,
    max_attempts: int = 1,
) -> Node:
    """判断修改影响哪些天，并提取需求补丁。"""

    def analyze_scope(state: TripState) -> dict[str, Any]:
        trace = _trace(state, "analyze_scope")
        plan = _plan_from_state(state)
        request = _request_from_state(state)
        if plan is None or request is None:
            return {
                "scope": ScopeDecision(
                    scope="unknown",
                    reason="缺少当前行程或需求",
                ).model_dump(mode="json"),
                "assistant_message": "当前没有可修改的行程，请先新建行程。",
                "trace": trace,
            }

        system_prompt = """你是旅行行程修改的影响范围分析器。只输出 JSON 对象。

scope 只能是：
- days：只重排部分天，affected_days 用 0 开始的索引，例如“第 2 天”输出 [1]。
- full：整单重排，例如换城市、换出发日期、改旅行天数、整体换风格、重新安排全部。
- budget：只改预算，不需要重排任何一天，affected_days 输出 []。
- unknown：无法判断，不要猜测。

request_patch 只放用户明确修改的需求字段；没有修改的字段必须省略，不要输出 null。
如果用户只修改某一天的安排，request_patch 省略。
如果用户修改偏好或节奏但没说具体哪一天，scope=days，affected_days 输出全部天的索引。
“改第 2 天”中的第 2 天是 0 开始索引 1。只输出 {"scope":"...","affected_days":[...],"request_patch":{...},"reason":"..."}。"""
        user_prompt = (
            f"当前需求：\n{request.model_dump_json()}\n\n"
            f"当前行程：\n{_plan_summary(plan)}\n\n"
            f"用户修改要求：{state.get('user_input', '')}\n\n"
            f"最近对话：\n{_render_messages(state.get('messages', []))}"
        )

        try:
            raw = llm.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_schema=ScopeDecision.model_json_schema(),
            )
            decision = ScopeDecision.model_validate(raw)
        except (LLMTransportError, LLMResponseError, ValidationError, ValueError):
            return {
                "scope": ScopeDecision(
                    scope="unknown",
                    reason="模型没有返回合法影响范围",
                ).model_dump(mode="json"),
                "assistant_message": "我没能判断这次要改哪几天，请直接说“只改第 2 天”或“整体重排”。",
                "trace": trace,
            }

        decision = decision.model_copy(
            update={"request_patch": _filter_unchanged_patch(decision.request_patch, request)}
        )
        normalized = _normalize_scope(
            decision,
            request.days,
            user_input=state.get("user_input", ""),
        )
        return {
            "scope": normalized.model_dump(mode="json"),
            "affected_days": normalized.affected_days,
            "request_patch": (
                normalized.request_patch.model_dump(mode="json", exclude_none=True)
                if normalized.request_patch is not None
                else None
            ),
            "assistant_message": None,
            "trace": trace,
        }

    return analyze_scope


def _filter_unchanged_patch(
    patch: RequestPatch | None,
    request: TravelRequest,
) -> RequestPatch | None:
    """模型常把未修改字段也回显出来；只保留真正变化的字段。"""

    if patch is None:
        return None
    current = request.model_dump(mode="json")
    changed = {
        key: value
        for key, value in patch.model_dump(exclude_none=True).items()
        if current.get(key) != value
    }
    return RequestPatch(**changed) if changed else None


def _normalize_scope(
    decision: ScopeDecision,
    day_count: int,
    *,
    user_input: str = "",
) -> ScopeDecision:
    """用确定性规则修正模型范围，避免越界或空范围进入重规划。"""

    patch = decision.request_patch
    patch_keys = (
        patch.model_dump(exclude_none=True).keys() if patch is not None else set()
    )
    if {"city", "start_date", "days"} & set(patch_keys):
        return ScopeDecision(
            scope="full",
            affected_days=list(range(day_count)),
            request_patch=patch,
            reason=decision.reason,
        )
    explicit_days = _explicit_day_indices(user_input, day_count)
    global_scope = any(
        keyword in user_input
        for keyword in (
            "整体",
            "全部",
            "所有天",
            "换城市",
            "换目的地",
            "换个城市",
            "换出发日期",
        )
    ) or bool(
        re.search(
            r"(改成|改为|变成|调整为)\s*([0-9]+|[一二三四五六七八九十]+)\s*天",
            user_input,
        )
    )
    if explicit_days and not global_scope:
        return ScopeDecision(
            scope="days",
            affected_days=explicit_days,
            request_patch=patch,
            reason=decision.reason or "用户明确指定了某一天",
        )
    if "预算" in user_input and not explicit_days and not global_scope:
        return ScopeDecision(
            scope="budget",
            affected_days=[],
            request_patch=patch,
            reason=decision.reason or "用户只提到预算",
        )
    if set(patch_keys) == {"budget_yuan"}:
        return ScopeDecision(
            scope="budget",
            affected_days=[],
            request_patch=patch,
            reason=decision.reason,
        )
    if decision.scope == "full":
        return ScopeDecision(
            scope="full",
            affected_days=list(range(day_count)),
            request_patch=patch,
            reason=decision.reason,
        )
    if decision.scope == "budget":
        return ScopeDecision(
            scope="budget",
            affected_days=[],
            request_patch=patch,
            reason=decision.reason,
        )
    if decision.scope != "days":
        return decision

    valid_days = sorted(
        {
            index
            for index in decision.affected_days
            if 0 <= index < day_count
        }
    )
    if not valid_days:
        valid_days = list(range(day_count))
    return ScopeDecision(
        scope="days",
        affected_days=valid_days,
        request_patch=patch,
        reason=decision.reason,
    )


_CN_DIGITS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def _explicit_day_indices(user_input: str, day_count: int) -> list[int]:
    """从“第 2 天”这类明确说法提取 0 开始索引。"""

    matches = re.findall(r"第\s*([0-9]+|[一二三四五六七八九十]+)\s*天", user_input)
    indices: set[int] = set()
    for raw in matches:
        if raw.isdigit():
            value = int(raw)
        else:
            value = _CN_DIGITS.get(raw, 0)
        index = value - 1
        if 0 <= index < day_count:
            indices.add(index)
    return sorted(indices)


def make_answer_question_node(llm: LLMClient) -> Node:
    """基于当前行程回答追问，不修改计划。"""

    def answer_question(state: TripState) -> dict[str, Any]:
        trace = _trace(state, "answer_question")
        plan = _plan_from_state(state)
        request = _request_from_state(state)
        system_prompt = """你是旅行行程问答助手。只输出 JSON 对象，字段为 answer。
只能依据提供的需求、行程和对话回答；资料不足时明确说“当前行程里没有这个信息”，不要编造。"""
        user_prompt = (
            f"当前需求：\n{request.model_dump_json() if request else '无'}\n\n"
            f"当前行程：\n{_plan_summary(plan)}\n\n"
            f"最近对话：\n{_render_messages(state.get('messages', []))}\n\n"
            f"用户问题：{state.get('user_input', '')}"
        )
        try:
            raw = llm.generate_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_schema=AnswerPayload.model_json_schema(),
            )
            answer = AnswerPayload.model_validate(raw).answer.strip()
        except (LLMTransportError, LLMResponseError, ValidationError, ValueError):
            answer = _fallback_answer(request, plan)

        return {
            "assistant_message": answer,
            "trace": trace,
        }

    return answer_question


def _fallback_answer(
    request: TravelRequest | None,
    plan: dict[str, Any] | None,
) -> str:
    if plan is None:
        return "当前还没有可回答的行程。"
    try:
        parsed = TripPlan.model_validate(plan)
    except ValidationError:
        return "当前行程结构不可读，无法回答。"
    if request is None:
        return f"当前行程共 {len(parsed.days)} 天，总花费 {parsed.budget.total_yuan} 元。"
    return (
        f"当前行程是 {parsed.city} {len(parsed.days)} 天，"
        f"总花费 {parsed.budget.total_yuan} 元，预算 {parsed.budget.budget_limit_yuan} 元。"
    )


def suggest_new_trip(state: TripState) -> dict[str, Any]:
    """当前会话已有行程时，引导用户显式新建而不是覆盖。"""

    return {
        "assistant_message": "这看起来是一个新行程。当前会话已有计划，请点击“新建行程”再输入，避免覆盖现有安排。",
        "trace": _trace(state, "suggest_new_trip"),
    }


def followup_clarification(state: TripState) -> dict[str, Any]:
    message = state.get("assistant_message") or "请补充要修改的内容。"
    return {
        "assistant_message": message,
        "trace": _trace(state, "followup_clarification"),
    }


def dump_decision(value: dict[str, Any] | None) -> str:
    return json.dumps(value, ensure_ascii=False)
