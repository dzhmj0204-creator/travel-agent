from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from travel_agent.domain.budget import compute_budget
from travel_agent.domain.plan import BudgetBreakdown, ItineraryDraft, TripPlan
from travel_agent.domain.request import TravelRequest
from travel_agent.domain.tools import ToolResult
from travel_agent.domain.validators import Issue, validate_plan
from travel_agent.graph.state import TripState
from travel_agent.observability.metrics import RunMetrics
from travel_agent.services.llm import (
    LLMClient,
    LLMResponseError,
    LLMTransportError,
)
from travel_agent.tools.poi import PoiCandidate, PoiProvider, PoiQuery
from travel_agent.tools.registry import ToolCall, ToolRegistry
from travel_agent.tools.weather import WeatherProvider, WeatherQuery


Node = Callable[[TripState], dict[str, Any]]

WEEKDAY_NAMES = "一二三四五六日"
PACE_LIMITS: dict[str, tuple[int, int]] = {
    "relaxed": (3, 360),
    "normal": (4, 600),
    "packed": (4, 720),
}


def _trace(state: TripState, name: str) -> list[str]:
    return [*state.get("trace", []), name]


def _append_unique(existing: list[str], new_items: list[str]) -> list[str]:
    merged = list(existing)
    for item in new_items:
        if item and item not in merged:
            merged.append(item)
    return merged


def _validation_error_summary(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for error in exc.errors()[:6]:
            location = ".".join(str(item) for item in error["loc"])
            parts.append(f"{location}: {error['msg']}")
        return "; ".join(parts)
    return str(exc)


def _request_from_state(state: TripState) -> TravelRequest | None:
    raw = state.get("request")
    if raw is None:
        return None
    return TravelRequest.model_validate(raw)


def _draft_from_state(state: TripState) -> ItineraryDraft | None:
    raw = state.get("itinerary")
    if raw is None:
        return None
    return ItineraryDraft.model_validate(raw)


def make_query_tools_node(
    *,
    weather: WeatherProvider,
    poi: PoiProvider,
    metrics: RunMetrics | None = None,
) -> Node:
    """并发查询天气与景点，单个工具失败只记录警告。"""

    registry = ToolRegistry()
    registry.register(
        "weather",
        lambda params: weather.fetch(WeatherQuery.model_validate(params)),
    )
    registry.register(
        "poi",
        lambda params: poi.fetch(PoiQuery.model_validate(params)),
    )

    def query_tools(state: TripState) -> dict[str, Any]:
        trace = _trace(state, "query_tools")
        request = _request_from_state(state)
        if request is None:
            return {
                "plan_status": "failed",
                "errors": [*state.get("errors", []), "缺少可规划的旅行需求"],
                "trace": trace,
            }

        end_date = request.start_date + timedelta(days=request.days - 1)
        poi_limit = min(10, max(6, request.days * 2))
        calls = [
            ToolCall(
                call_id="weather",
                name="weather",
                params={
                    "city": request.city,
                    "start_date": request.start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                },
            ),
            ToolCall(
                call_id="poi",
                name="poi",
                params={
                    "city": request.city,
                    "keywords": [],
                    "limit": poi_limit,
                },
            ),
        ]
        results = registry.run_many(calls, timeout_seconds=15.0)
        tool_results = {
            call_id: result.model_dump(mode="json")
            for call_id, result in results.items()
        }

        warnings: list[str] = []
        for call_id, result in results.items():
            if metrics is not None:
                metrics.record_tool(result)
            if result.ok:
                if result.message:
                    warnings.append(f"{call_id}: {result.message}")
                continue
            if call_id == "weather":
                warnings.append(
                    f"天气数据不可用：{result.message or result.error_code}"
                )
            else:
                warnings.append(
                    "景点数据不可用，行程可能依赖模型常识："
                    f"{result.message or result.error_code}"
                )

        return {
            "tool_results": tool_results,
            "warnings": _append_unique(state.get("warnings", []), warnings),
            "trace": trace,
        }

    return query_tools


def make_generate_itinerary_node(
    llm: LLMClient,
    *,
    max_attempts: int = 2,
) -> Node:
    """调用模型生成行程草稿；每次调用只做一次模型请求。"""

    def generate_itinerary(state: TripState) -> dict[str, Any]:
        trace = _trace(state, "generate_itinerary")
        request = _request_from_state(state)
        if request is None:
            return {
                "plan_status": "failed",
                "errors": [*state.get("errors", []), "缺少可规划的旅行需求"],
                "trace": trace,
            }

        attempt = state.get("plan_attempt", 0) + 1
        user_prompt = _itinerary_user_prompt(state, request, attempt)
        errors = list(state.get("errors", []))

        try:
            raw = llm.generate_json(
                system_prompt=_itinerary_system_prompt(request),
                user_prompt=user_prompt,
                json_schema=_generation_schema(),
            )
            draft = ItineraryDraft.model_validate(raw)
        except LLMTransportError as exc:
            return {
                "plan_attempt": attempt,
                "plan_status": "failed",
                "itinerary": None,
                "errors": [*errors, f"行程生成模型连接失败：{exc}"],
                "trace": trace,
            }
        except (LLMResponseError, ValidationError, ValueError) as exc:
            summary = _validation_error_summary(exc)
            errors.append(f"第 {attempt} 次行程生成失败：{summary}")
            update: dict[str, Any] = {
                "plan_attempt": attempt,
                "itinerary": None,
                "plan_feedback": [f"上一次输出未通过校验：{summary}"],
                "errors": errors,
                "trace": trace,
            }
            if attempt >= max_attempts:
                update["plan_status"] = "failed"
                errors.append(f"模型连续 {max_attempts} 次未能生成合法行程")
            return update

        return {
            "plan_attempt": attempt,
            "itinerary": draft.model_dump(mode="json"),
            "plan_feedback": [],
            "errors": errors,
            "trace": trace,
        }

    return generate_itinerary


def enrich_itinerary(state: TripState) -> dict[str, Any]:
    """用景点证据补齐坐标和地址，不覆盖模型已填写的字段。"""

    trace = _trace(state, "enrich_itinerary")
    draft = _draft_from_state(state)
    if draft is None:
        return {
            "plan_status": "failed",
            "errors": [*state.get("errors", []), "缺少待补全的行程草稿"],
            "trace": trace,
        }

    poi_result = state.get("tool_results", {}).get("poi", {})
    candidates: list[PoiCandidate] = []
    if poi_result.get("ok"):
        candidates = [
            PoiCandidate.model_validate(item)
            for item in poi_result.get("data") or []
        ]

    unmatched: list[str] = []
    for day in draft.days:
        day.transport = [
            leg for leg in day.transport if leg.from_name != leg.to_name
        ]
        for attraction in day.attractions:
            match = _match_candidate(attraction.name, candidates)
            if match is None:
                if candidates:
                    unmatched.append(attraction.name)
                continue
            if attraction.location is None:
                attraction.location = match.location
            if attraction.address is None:
                attraction.address = match.address
            if attraction.category is None:
                attraction.category = match.category

    warnings = list(state.get("warnings", []))
    if unmatched:
        names = "、".join(dict.fromkeys(unmatched))
        warnings.append(f"以下景点未在景点证据中匹配：{names}")

    return {
        "itinerary": draft.model_dump(mode="json"),
        "warnings": warnings,
        "trace": trace,
    }


def validate_itinerary_node(state: TripState) -> dict[str, Any]:
    """执行结构、业务和预算校验，并给出下一轮反馈。"""

    trace = _trace(state, "validate_itinerary")
    draft = _draft_from_state(state)
    request = _request_from_state(state)
    if draft is None or request is None:
        return {
            "plan_status": "failed",
            "errors": [*state.get("errors", []), "校验阶段缺少行程或需求"],
            "trace": trace,
        }

    budget = compute_budget(draft, request.budget_yuan)
    preview = TripPlan(
        plan_id="preview",
        plan_version=1,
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


def finalize_plan(state: TripState) -> dict[str, Any]:
    """组装可持久化的 TripPlan，并把警告汇总为最终状态。"""

    trace = _trace(state, "finalize_plan")
    draft = _draft_from_state(state)
    raw_budget = state.get("budget")
    if draft is None or raw_budget is None:
        return {
            "plan_status": "failed",
            "errors": [*state.get("errors", []), "定稿阶段缺少行程或预算"],
            "trace": trace,
        }

    budget = BudgetBreakdown.model_validate(raw_budget)
    previous_plan = state.get("previous_plan")
    previous_version = (
        int(previous_plan.get("plan_version", 0))
        if isinstance(previous_plan, dict)
        else 0
    )
    plan_id = (
        str(previous_plan.get("plan_id"))
        if isinstance(previous_plan, dict) and previous_plan.get("plan_id")
        else uuid4().hex
    )
    plan_version = max(previous_version, state.get("plan_version", 0)) + 1
    plan = TripPlan(
        plan_id=plan_id,
        plan_version=plan_version,
        budget=budget,
        **draft.model_dump(),
    )

    warnings = list(state.get("warnings", []))
    for index, day in enumerate(plan.days[:-1]):
        if day.hotel is None:
            warnings.append(
                f"第 {index + 1} 天缺少住宿安排，预算未包含住宿费用"
            )
    for issue in state.get("issues", []):
        if issue.get("code") == "E_OVER_BUDGET":
            warnings.append(
                f"超出预算 {budget.over_by_yuan} 元"
                f"（总花费 {budget.total_yuan} 元，预算 {budget.budget_limit_yuan} 元）"
            )
        elif issue.get("level") == "warning":
            warnings.append(f"{issue.get('code')}: {issue.get('message')}")
    warnings = _append_unique([], warnings)
    if state.get("scope") is not None:
        changed_days = list(state.get("changed_days") or [])
    else:
        changed_days = list(range(len(plan.days)))

    return {
        "plan": plan.model_dump(mode="json"),
        "plan_version": plan.plan_version,
        "changed_days": changed_days,
        "plan_status": "degraded" if warnings else "planned",
        "warnings": warnings,
        "trace": trace,
    }


def mark_plan_failed(state: TripState) -> dict[str, Any]:
    trace = _trace(state, "plan_failed")
    errors = list(state.get("errors", []))
    if not errors:
        errors.append("行程规划失败")
    previous_plan = state.get("previous_plan")
    plan_version = (
        int(previous_plan.get("plan_version", 0))
        if isinstance(previous_plan, dict)
        else state.get("plan_version", 0)
    )
    return {
        "plan_status": "failed",
        "plan": previous_plan,
        "plan_version": plan_version,
        "errors": errors,
        "trace": trace,
    }


def _itinerary_system_prompt(request: TravelRequest) -> str:
    max_attractions, max_minutes = PACE_LIMITS[request.pace.value]
    return f"""你是中文旅行行程规划器。你只输出 JSON 对象，不输出 Markdown、解释或思考过程。

规则：
1. 输出必须严格符合给定 JSON Schema，顶层只含 city、start_date、days、overall_suggestions，禁止输出预算汇总。
2. city 必须等于「{request.city}」，start_date 必须等于 {request.start_date.isoformat()}。
3. days 数组长度必须等于 {request.days}；第 i 天的 day_index 必须是 i，日期必须连续。
4. 优先从候选景点中选择，并尽量原样复制名称、地址、类别和经纬度；候选不足时才补充常识景点。
5. 每天至少 1 个景点，最多 {max_attractions} 个；必须安排 lunch 和 dinner；除最后一天外，每天必须安排 hotel。
6. 游览时长加交通时长每天不超过 {max_minutes} 分钟；不要输出 from_name 与 to_name 相同的交通段，没有交通段时 transport 留空数组。
7. 总预算 {request.budget_yuan} 元，日均参考 {request.budget_yuan // request.days} 元；门票、餐饮、住宿、交通都给合理整数估价。
8. 不确定门票价格时填 0，不要编造精确价格。
9. 只使用真实存在的景点，不要虚构名称或地址。
10. 输出前自检：days 长度正确；每天 attractions 至少 1 个；每天 meals 同时包含 lunch 和 dinner；除最后一天外每天 hotel 不为 null。

下面是一天的结构示例，只示意字段形状，不要照抄城市和日期：
{{"date":"2026-12-02","day_index":0,"summary":"西湖慢游","attractions":[{{"name":"西湖","address":"杭州市西湖区龙井路1号","location":{{"longitude":120.1485,"latitude":30.2431}},"category":"自然风景","visit_minutes":120,"ticket_yuan":0,"notes":null}}],"meals":[{{"slot":"lunch","name":"楼外楼","estimated_yuan":100,"notes":null}},{{"slot":"dinner","name":"知味观","estimated_yuan":80,"notes":null}}],"hotel":{{"name":"西湖边酒店","estimated_yuan_per_night":400}},"transport":[],"notes":[]}}"""


def _itinerary_user_prompt(
    state: TripState,
    request: TravelRequest,
    attempt: int,
) -> str:
    date_lines = [
        f"{request.start_date + timedelta(days=index)}"
        f"（周{WEEKDAY_NAMES[(request.start_date + timedelta(days=index)).weekday()]}）"
        for index in range(request.days)
    ]
    feedback = state.get("plan_feedback", [])
    feedback_block = "\n".join(f"- {item}" for item in feedback) or "无"
    return f"""旅行需求：
{request.model_dump_json()}

日期列表（必须逐项使用）：
{chr(10).join(f"- 第 {index} 天：{value}" for index, value in enumerate(date_lines))}

天气证据：
{_render_weather(state)}

候选景点：
{_render_pois(state)}

上一轮反馈（第 {attempt} 次尝试）：
{feedback_block}

硬性自检清单：
- days 数组长度必须等于 {request.days}
- 每天 meals 必须同时包含 lunch 和 dinner
- 前 {max(0, request.days - 1)} 天 hotel 不能为 null

请生成完整行程，只输出 JSON。"""


def _render_weather(state: TripState) -> str:
    result = state.get("tool_results", {}).get("weather")
    if not result:
        return "未查询"
    if not result.get("ok"):
        return f"不可用：{result.get('message') or result.get('error_code')}"
    lines = []
    for day in result.get("data") or []:
        lines.append(
            f"- {day['date']}：{day['condition']}，"
            f"{day['temp_low_c']}~{day['temp_high_c']}℃，"
            f"降水概率 {day.get('precipitation_probability')}%"
        )
    return "\n".join(lines) or "无数据"


def _render_pois(state: TripState) -> str:
    result = state.get("tool_results", {}).get("poi")
    if not result:
        return "未查询"
    if not result.get("ok"):
        return f"不可用：{result.get('message') or result.get('error_code')}"
    lines = []
    for item in result.get("data") or []:
        location = item.get("location") or {}
        lines.append(
            f"- {item['name']}｜{item.get('category') or '未分类'}｜"
            f"{item.get('address') or '地址未知'}｜"
            f"{location.get('longitude')},{location.get('latitude')}"
        )
    return "\n".join(lines) or "无候选"


def _normalize_name(name: str) -> str:
    return (
        name.strip()
        .replace(" ", "")
        .replace("风景区", "")
        .replace("景区", "")
    )


def _match_candidate(
    name: str,
    candidates: list[PoiCandidate],
) -> PoiCandidate | None:
    target = _normalize_name(name)
    if not target:
        return None
    for candidate in candidates:
        current = _normalize_name(candidate.name)
        if not current:
            continue
        if current == target or current in target or target in current:
            return candidate
    return None


def _completeness_issues(draft: ItineraryDraft) -> list[Issue]:
    """检查旅行计划的最低完整性：餐食与住宿。"""
    issues: list[Issue] = []
    for index, day in enumerate(draft.days):
        missing: list[str] = []
        slots = {meal.slot for meal in day.meals}
        if "lunch" not in slots:
            missing.append("午餐")
        if "dinner" not in slots:
            missing.append("晚餐")
        if index < len(draft.days) - 1 and day.hotel is None:
            missing.append("住宿")
        if missing:
            issues.append(
                Issue(
                    level="error",
                    code="E_PLAN_INCOMPLETE",
                    field_path=f"days[{index}]",
                    message=(
                        f"第 {index + 1} 天缺少"
                        f"{'、'.join(missing)}"
                    ),
                )
            )
    return issues


def _generation_schema() -> dict[str, Any]:
    """在生成侧收紧数组下限，领域模型本身保持宽松以复用校验器。"""
    schema = ItineraryDraft.model_json_schema()
    day_schema = schema.get("$defs", {}).get("DayPlan", {})
    properties = day_schema.get("properties", {})
    if "attractions" in properties:
        properties["attractions"]["minItems"] = 1
    if "meals" in properties:
        properties["meals"]["minItems"] = 2
    return schema
