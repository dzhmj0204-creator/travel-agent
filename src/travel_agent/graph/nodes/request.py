from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from travel_agent.domain.request import (
    TravelRequestDraft,
    build_clarification,
    missing_required_fields,
    to_travel_request,
)
from travel_agent.graph.state import TripState
from travel_agent.services.llm import (
    LLMClient,
    LLMResponseError,
    LLMTransportError,
)


Node = Callable[[TripState], dict[str, Any]]


def _today_in_shanghai() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def build_request_system_prompt(today: date) -> str:
    weekday_names = "一二三四五六日"
    today_weekday = weekday_names[today.weekday()]
    this_monday = today - timedelta(days=today.weekday())
    this_friday = this_monday + timedelta(days=4)
    next_monday = this_monday + timedelta(days=7)
    next_friday = next_monday + timedelta(days=4)
    tomorrow = today + timedelta(days=1)
    day_after_tomorrow = today + timedelta(days=2)
    return f"""你是旅行需求解析器。今天是 {today.isoformat()}，星期{today_weekday}。

你的任务是从用户输入中提取明确给出的旅行需求，不猜测用户没有提供的信息。

规则：
1. city 是目的地城市中文名，去掉末尾“市”；无法确定时输出 null。
2. start_date 使用 YYYY-MM-DD。必须使用下面给出的日期基准，不要自行心算：
   - 明天：{tomorrow.isoformat()}
   - 后天：{day_after_tomorrow.isoformat()}
   - 本周五：{this_friday.isoformat()}
   - 下周一：{next_monday.isoformat()}
   - 下周五：{next_friday.isoformat()}
   不带年份的日期选择今天之后的最近一次；无法唯一确定时输出 null。
3. days 是旅行天数，必须是 1 到 30 的整数；“三天”转换为 3。
4. budget_yuan 是总预算，单位为元；“两千”“2000元”“预算2000左右”都输出 2000。
5. preferences 只能从以下受控值中选择：自然风景、历史文化、美食、博物馆、建筑、摄影、亲子、购物、夜生活、休闲。
6. “不想太紧凑”描述节奏，必须放入 pace，不要重复放入 preferences。
7. pace 只能是 relaxed、normal、packed 之一；无法判断时输出 null。
8. 不属于受控偏好、但用户明确提出的要求，放入 notes；不要自行添加要求。
9. 只输出 JSON 对象，不要输出 Markdown、解释或思考过程。

示例输入：我想去杭州旅游三天，预算两千，喜欢自然风景，不想太紧凑。
示例输出：{{"city":"杭州","start_date":null,"days":3,"budget_yuan":2000,"preferences":["自然风景"],"pace":"relaxed","notes":[]}}"""


def _validation_error_summary(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for error in exc.errors()[:4]:
            location = ".".join(str(item) for item in error["loc"])
            parts.append(f"{location}: {error['msg']}")
        return "; ".join(parts)
    return str(exc)


def _failed_update(
    state: TripState,
    *,
    message: str,
    errors: list[str],
    trace: list[str],
) -> dict[str, Any]:
    errors = [*errors, message]
    return {
        "status": "failed",
        "draft": None,
        "request": None,
        "missing_fields": [],
        "clarification": None,
        "errors": errors,
        "trace": trace,
    }


def make_extract_request_node(
    llm: LLMClient,
    *,
    max_attempts: int = 2,
    today: date | None = None,
) -> Node:
    def extract_request(state: TripState) -> dict[str, Any]:
        trace = [*state.get("trace", []), "extract_request"]
        errors = list(state.get("errors", []))
        user_input = state.get("user_input", "").strip()
        if not user_input:
            return _failed_update(
                state,
                message="用户输入为空",
                errors=errors,
                trace=trace,
            )

        current_date = today or _today_in_shanghai()
        system_prompt = build_request_system_prompt(current_date)
        schema = TravelRequestDraft.model_json_schema()
        last_error: str | None = None

        for attempt in range(1, max_attempts + 1):
            retry_instruction = ""
            if last_error:
                retry_instruction = (
                    "\n\n上一次输出未通过校验。"
                    f"错误：{last_error}。请修正后只输出符合 JSON Schema 的对象。"
                )
            user_prompt = f"用户旅行需求：{user_input}{retry_instruction}"

            try:
                raw = llm.generate_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    json_schema=schema,
                )
                draft = TravelRequestDraft.model_validate(raw)
                return {
                    "draft": draft.model_dump(mode="json"),
                    "errors": errors,
                    "trace": trace,
                }
            except LLMTransportError as exc:
                return _failed_update(
                    state,
                    message=f"模型连接失败：{exc}",
                    errors=errors,
                    trace=trace,
                )
            except (LLMResponseError, ValidationError, ValueError) as exc:
                last_error = _validation_error_summary(exc)
                errors.append(f"第 {attempt} 次提取失败：{last_error}")

        return _failed_update(
            state,
            message=f"模型连续 {max_attempts} 次未能生成合法需求",
            errors=errors,
            trace=trace,
        )

    return extract_request


def make_merge_request_node(
    llm: LLMClient,
    *,
    max_attempts: int = 2,
    today: date | None = None,
) -> Node:
    """把用户澄清补充合并进已有需求草稿，而不是重新猜测整份需求。"""

    def merge_request(state: TripState) -> dict[str, Any]:
        trace = [*state.get("trace", []), "merge_request"]
        errors = list(state.get("errors", []))
        user_input = state.get("user_input", "").strip()
        prior = state.get("draft")
        if not user_input:
            return _failed_update(
                state,
                message="用户补充为空",
                errors=errors,
                trace=trace,
            )

        current_date = today or _today_in_shanghai()
        system_prompt = (
            build_request_system_prompt(current_date)
            + "\n\n这是多轮澄清场景：你会收到一份已有需求草稿和用户的新补充。"
            "只更新用户明确提到的字段，保留草稿中已有的其他字段；"
            "不得补全用户没有提供的信息。用户明确修改某个字段时，以新说法为准。"
        )
        schema = TravelRequestDraft.model_json_schema()
        last_error: str | None = None

        for attempt in range(1, max_attempts + 1):
            retry_instruction = ""
            if last_error:
                retry_instruction = (
                    "\n\n上一次输出未通过校验。"
                    f"错误：{last_error}。请修正后只输出符合 JSON Schema 的对象。"
                )
            user_prompt = (
                "已有需求草稿：\n"
                f"{prior if prior is not None else '{}'}\n\n"
                f"用户补充：{user_input}{retry_instruction}"
            )
            try:
                raw = llm.generate_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    json_schema=schema,
                )
                draft = TravelRequestDraft.model_validate(raw)
                return {
                    "draft": draft.model_dump(mode="json"),
                    "errors": errors,
                    "trace": trace,
                }
            except LLMTransportError as exc:
                return _failed_update(
                    state,
                    message=f"模型连接失败：{exc}",
                    errors=errors,
                    trace=trace,
                )
            except (LLMResponseError, ValidationError, ValueError) as exc:
                last_error = _validation_error_summary(exc)
                errors.append(f"第 {attempt} 次澄清合并失败：{last_error}")

        return _failed_update(
            state,
            message=f"模型连续 {max_attempts} 次未能合并澄清信息",
            errors=errors,
            trace=trace,
        )

    return merge_request


def validate_request(state: TripState) -> dict[str, Any]:
    trace = [*state.get("trace", []), "validate_request"]
    errors = list(state.get("errors", []))
    if state.get("status") == "failed":
        return {"trace": trace}

    raw_draft = state.get("draft")
    if raw_draft is None:
        return _failed_update(
            state,
            message="提取节点没有返回需求草稿",
            errors=errors,
            trace=trace,
        )

    try:
        draft = TravelRequestDraft.model_validate(raw_draft)
    except ValidationError as exc:
        return _failed_update(
            state,
            message=f"状态中的需求草稿不合法：{_validation_error_summary(exc)}",
            errors=errors,
            trace=trace,
        )

    missing = missing_required_fields(draft)
    if missing:
        clarification = build_clarification(missing)
        return {
            "status": "needs_clarification",
            "request": None,
            "missing_fields": missing,
            "clarification": clarification,
            "errors": errors,
            "trace": trace,
        }

    try:
        request = to_travel_request(draft)
    except ValueError as exc:
        return _failed_update(
            state,
            message=str(exc),
            errors=errors,
            trace=trace,
        )

    return {
        "status": "ready",
        "request": request.model_dump(mode="json"),
        "missing_fields": [],
        "clarification": None,
        "errors": errors,
        "trace": trace,
    }


def ask_clarification(state: TripState) -> dict[str, Any]:
    return {"trace": [*state.get("trace", []), "ask_clarification"]}


def finalize_request(state: TripState) -> dict[str, Any]:
    return {"trace": [*state.get("trace", []), "finalize_request"]}


def mark_failed(state: TripState) -> dict[str, Any]:
    return {"trace": [*state.get("trace", []), "failed"]}
