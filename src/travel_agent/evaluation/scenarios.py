from __future__ import annotations

from travel_agent.evaluation.checks import (
    check,
    check_budget,
    check_changed_days,
    check_day_changed,
    check_error_contains,
    check_evidence,
    check_last_message_contains,
    check_llm_count,
    check_outcome,
    check_plan_matches_request,
    check_plan_version,
    check_structure,
    check_trace,
    check_unchanged_days,
    check_warning_contains,
)
from travel_agent.evaluation.fixtures import (
    DEFAULT_START,
    day_payload,
    itinerary_payload,
    request_payload,
)
from travel_agent.evaluation.types import (
    CheckResult,
    Scenario,
    ScenarioObservation,
    Turn,
)


def _verify_a01(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check("存在行程", turn.plan is not None),
    ]
    if turn.plan is not None:
        checks += check_plan_matches_request(turn)
        checks += check_structure(turn)
        checks += check_budget(turn, within=True)
        checks += check_evidence(turn, "杭州")
        checks.append(check_changed_days(turn, [0, 1, 2]))
        checks.append(check_plan_version(turn, 1))
    checks += check_trace(
        turn,
        required=(
            "extract_request",
            "validate_request",
            "query_tools",
            "generate_itinerary",
            "enrich_itinerary",
            "validate_itinerary",
            "finalize_plan",
        ),
        exact_count={"extract_request": 1, "generate_itinerary": 1},
    )
    checks += [
        check_llm_count(dict(obs.calls_by_kind), "TravelRequestDraft", 1),
        check_llm_count(dict(obs.calls_by_kind), "ItineraryDraft", 1),
    ]
    return checks


def _verify_a02(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    return [
        check_outcome(turn, "needs_clarification"),
        check(
            "缺失字段只有 start_date",
            turn.missing_fields == ["start_date"],
            f"实际 {turn.missing_fields}",
        ),
        check("没有生成行程", turn.plan is None),
        check_last_message_contains(turn, "出发日期"),
        *check_trace(
            turn,
            required=("extract_request", "validate_request", "ask_clarification"),
            absent=("query_tools", "generate_itinerary"),
        ),
    ]


def _verify_a03(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    return [
        check_outcome(turn, "needs_clarification"),
        check(
            "列出全部核心缺失字段",
            turn.missing_fields == ["city", "start_date", "days", "budget_yuan"],
            f"实际 {turn.missing_fields}",
        ),
        check("没有生成行程", turn.plan is None),
        check_last_message_contains(turn, "目的地"),
    ]


def _verify_a04(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check("存在行程", turn.plan is not None),
        check_error_contains(turn, "第 1 次提取失败"),
        check_llm_count(dict(obs.calls_by_kind), "TravelRequestDraft", 2),
        *check_trace(
            turn,
            required=("extract_request", "validate_request", "finalize_plan"),
            exact_count={"extract_request": 1},
        ),
    ]
    if turn.plan is not None:
        checks += check_plan_matches_request(turn)
        checks += check_budget(turn, within=True)
    return checks


def _verify_a05(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    return [
        check_outcome(turn, "failed"),
        check("没有生成行程", turn.plan is None),
        check_error_contains(turn, "第 1 次提取失败"),
        check_error_contains(turn, "连续 2 次"),
        check_error_contains(turn, "days"),
        check_llm_count(dict(obs.calls_by_kind), "TravelRequestDraft", 2),
        *check_trace(
            turn,
            required=("extract_request", "validate_request", "failed"),
            absent=("query_tools", "generate_itinerary"),
        ),
    ]


def _verify_a06(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check(
            "相对日期被解析为 2026-12-11",
            (turn.request or {}).get("start_date") == "2026-12-11",
            f"实际 {(turn.request or {}).get('start_date')}",
        ),
    ]
    if turn.plan is not None:
        checks.append(
            check(
                "行程首日使用解析后的日期",
                turn.plan["days"][0]["date"] == "2026-12-11",
                f"实际 {turn.plan['days'][0]['date']}",
            )
        )
        checks += check_plan_matches_request(turn)
        checks += check_structure(turn)
        checks += check_budget(turn, within=True)
    return checks


def _verify_b01(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check("存在行程", turn.plan is not None),
    ]
    if turn.plan is not None:
        checks += check_plan_matches_request(turn)
        checks += check_structure(turn)
        checks += check_budget(turn, within=True)
        checks += check_evidence(turn, "成都")
        checks.append(check_changed_days(turn, [0, 1, 2, 3, 4]))
        checks.append(check_plan_version(turn, 1))
    return checks


def _verify_b02(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "degraded"),
        check("降级仍返回行程", turn.plan is not None),
        check_warning_contains(turn, "天气数据不可用"),
    ]
    if turn.plan is not None:
        checks += check_structure(turn)
        checks += check_budget(turn, within=True)
    return checks


def _verify_b03(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "degraded"),
        check("降级仍返回行程", turn.plan is not None),
        check_warning_contains(turn, "景点数据不可用"),
        check_warning_contains(turn, "W_MISSING_LOCATION"),
    ]
    if turn.plan is not None:
        first = turn.plan["days"][0]["attractions"][0]
        checks.append(
            check(
                "无景点证据时不伪造坐标",
                first.get("location") is None,
                f"location={first.get('location')}",
            )
        )
        checks += check_structure(turn)
        checks += check_budget(turn, within=True)
    return checks


def _verify_b04(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check("存在行程", turn.plan is not None),
        check_error_contains(turn, "第 1 次行程生成失败"),
        check_llm_count(dict(obs.calls_by_kind), "ItineraryDraft", 2),
        *check_trace(
            turn,
            exact_count={"generate_itinerary": 2, "finalize_plan": 1},
        ),
    ]
    if turn.plan is not None:
        checks += check_structure(turn)
        checks += check_budget(turn, within=True)
    return checks


def _verify_b05(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check("存在行程", turn.plan is not None),
        check_llm_count(dict(obs.calls_by_kind), "ItineraryDraft", 2),
        *check_trace(
            turn,
            exact_count={"generate_itinerary": 2, "finalize_plan": 1},
        ),
    ]
    if turn.plan is not None:
        checks += check_budget(turn, within=True)
        checks.append(
            check(
                "重试后没有超支警告",
                not any("超出预算" in warning for warning in turn.warnings),
                f"warnings={turn.warnings}",
            )
        )
    return checks


def _verify_b06(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    return [
        check_outcome(turn, "failed"),
        check("没有生成行程", turn.plan is None),
        check_error_contains(turn, "第 1 次行程生成失败"),
        check_error_contains(turn, "连续 2 次"),
        check_llm_count(dict(obs.calls_by_kind), "ItineraryDraft", 2),
        *check_trace(
            turn,
            required=("generate_itinerary", "plan_failed"),
            exact_count={"generate_itinerary": 2},
        ),
    ]


def _verify_b07(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "planned"),
        check("存在行程", turn.plan is not None),
        check_llm_count(dict(obs.calls_by_kind), "ItineraryDraft", 2),
        *check_trace(turn, exact_count={"generate_itinerary": 2}),
    ]
    plan_calls = [
        call for call in obs.calls if call["kind"] == "ItineraryDraft"
    ]
    checks.append(
        check(
            "第二次生成收到 E_CITY_MISMATCH 反馈",
            len(plan_calls) >= 2 and "E_CITY_MISMATCH" in plan_calls[1]["user_prompt"],
            "重试必须把校验反馈带入下一次提示词",
        )
    )
    if turn.plan is not None:
        checks += check_plan_matches_request(turn)
    return checks


def _verify_c01(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    checks = [
        check_outcome(first, "needs_clarification"),
        check_outcome(second, "planned"),
        check("第一轮没有生成行程", first.plan is None),
        check("第二轮生成行程", second.plan is not None),
    ]
    request_calls = [
        call for call in obs.calls if call["kind"] == "TravelRequestDraft"
    ]
    checks.append(
        check(
            "澄清轮使用合并提示词",
            len(request_calls) >= 2 and "已有需求草稿" in request_calls[1]["user_prompt"],
            "第二轮必须携带上一轮草稿，而不是重新猜",
        )
    )
    if second.plan is not None:
        checks += check_plan_matches_request(second)
        checks += check_structure(second)
        checks += check_budget(second, within=True)
        checks.append(check_plan_version(second, 1))
    return checks


def _verify_c02(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    checks = [
        check_outcome(second, "planned"),
        check_changed_days(second, [1]),
        check_plan_version(second, 2),
        *check_unchanged_days(first.plan, second.plan, (0, 2)),
        check_day_changed(first.plan, second.plan, 1),
        *check_trace(
            second,
            required=("classify_intent", "analyze_scope", "replan_days", "finalize_plan"),
            absent=("query_tools", "generate_itinerary"),
            exact_count={"replan_days": 1},
        ),
    ]
    return checks


def _verify_c03(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    checks = [
        check_outcome(second, "planned"),
        check(
            "偏好补丁写入需求",
            (second.request or {}).get("pace") == "relaxed",
            f"实际 {(second.request or {}).get('pace')}",
        ),
        check_changed_days(second, [1]),
        check_plan_version(second, 2),
        *check_unchanged_days(first.plan, second.plan, (0, 2)),
        check_day_changed(first.plan, second.plan, 1),
    ]
    return checks


def _verify_c04(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    checks = [
        check_outcome(second, "planned"),
        check(
            "整单重排应用节奏补丁",
            (second.request or {}).get("pace") == "packed",
            f"实际 {(second.request or {}).get('pace')}",
        ),
        check_changed_days(second, [0, 1, 2]),
        check_plan_version(second, 2),
        check_day_changed(first.plan, second.plan, 0),
        *check_trace(
            second,
            required=("query_tools", "generate_itinerary", "finalize_plan"),
            absent=("replan_days",),
            exact_count={"generate_itinerary": 1},
        ),
    ]
    return checks


def _verify_c05(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    checks = [
        check_outcome(second, "planned"),
        check_changed_days(second, []),
        check_plan_version(second, 2),
        *check_unchanged_days(first.plan, second.plan, (0, 1, 2)),
        *check_budget(second, within=True),
        check(
            "预算上限更新为 3000",
            ((second.plan or {}).get("budget") or {}).get("budget_limit_yuan") == 3000,
            f"实际 {((second.plan or {}).get('budget') or {}).get('budget_limit_yuan')}",
        ),
        *check_trace(
            second,
            required=("prepare_budget_replan", "validate_replan", "finalize_plan"),
            absent=("replan_days", "generate_itinerary", "query_tools"),
        ),
    ]
    return checks


def _verify_c06(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    checks = [
        check_outcome(second, "degraded"),
        check_changed_days(second, []),
        check_plan_version(second, 2),
        *check_unchanged_days(first.plan, second.plan, (0, 1, 2)),
        *check_budget(second, within=False),
        check_warning_contains(second, "超出预算"),
    ]
    return checks


def _verify_c07(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    return [
        check_outcome(second, "answered"),
        check("行程保持 planned", second.trip_status == "planned"),
        check("行程逐字段未变化", first.plan == second.plan),
        check_changed_days(second, []),
        check_plan_version(second, 1),
        check_last_message_contains(second, "第 2 天"),
        *check_trace(
            second,
            required=("classify_intent", "answer_question"),
            absent=("replan_days", "generate_itinerary", "query_tools"),
        ),
    ]


def _verify_c08(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    return [
        check_outcome(second, "new_trip_suggested"),
        check("行程保持 planned", second.trip_status == "planned"),
        check("旧行程逐字段未变化", first.plan == second.plan),
        check_plan_version(second, 1),
        check_last_message_contains(second, "新建行程"),
        *check_trace(
            second,
            required=("classify_intent", "suggest_new_trip"),
            absent=("replan_days", "generate_itinerary"),
        ),
    ]


def _verify_c09(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    return [
        check("无法判断范围时保持原行程", second.trip_status == "planned"),
        check("旧行程逐字段未变化", first.plan == second.plan),
        check_plan_version(second, 1),
        check_last_message_contains(second, "请补充"),
        *check_trace(
            second,
            required=("analyze_scope", "followup_clarification"),
            absent=("replan_days", "generate_itinerary"),
        ),
    ]


def _verify_d01(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    return [
        check_outcome(turn, "failed"),
        check("没有生成行程", turn.plan is None),
        check_error_contains(turn, "模型连接失败"),
        check_llm_count(dict(obs.calls_by_kind), "TravelRequestDraft", 1),
        *check_trace(
            turn,
            required=("extract_request", "failed"),
            absent=("query_tools", "generate_itinerary"),
        ),
    ]


def _verify_d02(obs: ScenarioObservation) -> list[CheckResult]:
    first, second = obs.turns[0], obs.turns[1]
    return [
        check_outcome(second, "failed"),
        check("失败后保留上一版行程", second.plan == first.plan),
        check_plan_version(second, 1),
        *check_unchanged_days(first.plan, second.plan, (0, 1, 2)),
        check_error_contains(second, "第 2 天连续 2 次"),
        check_llm_count(dict(obs.calls_by_kind), "DayPlan", 2),
    ]


def _verify_d03(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    checks = [
        check_outcome(turn, "degraded"),
        check("降级仍返回行程", turn.plan is not None),
        check_warning_contains(turn, "未在景点证据中匹配"),
        check_warning_contains(turn, "W_MISSING_LOCATION"),
    ]
    if turn.plan is not None:
        first = turn.plan["days"][0]["attractions"][0]
        checks.append(
            check(
                "未匹配景点不写坐标",
                first.get("location") is None,
                f"location={first.get('location')}",
            )
        )
    return checks


def _verify_d04(obs: ScenarioObservation) -> list[CheckResult]:
    turn = obs.final
    return [
        check_outcome(turn, "degraded"),
        check("重复景点不阻断生成", turn.plan is not None),
        check_warning_contains(turn, "重复安排景点"),
        *check_budget(turn, within=True),
    ]


def _transport_error(message: str) -> Exception:
    from travel_agent.services.llm import LLMTransportError

    return LLMTransportError(message)


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        scenario_id="A01-complete-fixed-date",
        category="需求理解",
        description="完整日期与预算输入，一次生成三日杭州计划",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元，喜欢自然风景，节奏轻松。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(pace="relaxed"),
                    ),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
        ),
        verify=_verify_a01,
    ),
    Scenario(
        scenario_id="A02-missing-start-date",
        category="需求理解",
        description="缺少出发日期时只追问日期，不进入规划",
        turns=(
            Turn(
                text="我想去杭州旅游三天，预算2000元，喜欢自然风景。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(start=None),
                    ),
                },
            ),
        ),
        verify=_verify_a02,
    ),
    Scenario(
        scenario_id="A03-vague-request",
        category="需求理解",
        description="“我想出去玩”列出全部核心缺失字段",
        turns=(
            Turn(
                text="我想出去玩。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(
                            city=None,
                            start=None,
                            days=None,
                            budget_yuan=None,
                            preferences=(),
                            pace=None,
                        ),
                    ),
                },
            ),
        ),
        verify=_verify_a03,
    ),
    Scenario(
        scenario_id="A04-extract-retry",
        category="需求理解",
        description="首次需求越界，第二次修好后继续规划",
        turns=(
            Turn(
                text="2026年12月2日去杭州40天，预算20000元。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(days=40, budget_yuan=20000),
                        request_payload(),
                    ),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
        ),
        verify=_verify_a04,
    ),
    Scenario(
        scenario_id="A05-extract-persistent-failure",
        category="需求理解",
        description="连续两次需求越界，失败并保留具体校验原因",
        turns=(
            Turn(
                text="2026年12月2日去杭州40天，预算20000元。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(days=40, budget_yuan=20000),
                        request_payload(days=40, budget_yuan=20000),
                    ),
                },
            ),
        ),
        verify=_verify_a05,
    ),
    Scenario(
        scenario_id="A06-relative-date",
        category="需求理解",
        description="“下周五”解析为 2026-12-11 并贯穿到计划日期",
        turns=(
            Turn(
                text="下周五去杭州三天，预算2000元，喜欢自然风景。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(start=DEFAULT_START.replace(day=11)),
                    ),
                    "ItineraryDraft": (
                        itinerary_payload(start=DEFAULT_START.replace(day=11)),
                    ),
                },
            ),
        ),
        verify=_verify_a06,
    ),
    Scenario(
        scenario_id="B01-five-day-chengdu",
        category="计划质量",
        description="五日成都计划结构与预算完整，景点来自城市证据",
        turns=(
            Turn(
                text="2026年12月2日去成都5天，预算4000元，喜欢历史文化和美食。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(
                            city="成都",
                            days=5,
                            budget_yuan=4000,
                            preferences=("历史文化", "美食"),
                            pace="normal",
                        ),
                    ),
                    "ItineraryDraft": (
                        itinerary_payload(
                            city="成都",
                            days=5,
                            names_by_day=[
                                ["宽窄巷子"],
                                ["锦里"],
                                ["武侯祠"],
                                ["杜甫草堂"],
                                ["成都博物馆"],
                            ],
                        ),
                    ),
                },
            ),
        ),
        verify=_verify_b01,
    ),
    Scenario(
        scenario_id="B02-weather-degraded",
        category="计划质量",
        description="天气工具失败时仍出行程，并明确标注降级原因",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
        ),
        verify=_verify_b02,
        providers="weather_down",
    ),
    Scenario(
        scenario_id="B03-poi-degraded",
        category="计划质量",
        description="景点工具失败时不伪造坐标，并保留可见警告",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
        ),
        verify=_verify_b03,
        providers="poi_down",
    ),
    Scenario(
        scenario_id="B04-schema-retry",
        category="计划质量",
        description="首次行程结构非法，第二次合法后成功",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (
                        {"city": "杭州"},
                        itinerary_payload(),
                    ),
                },
            ),
        ),
        verify=_verify_b04,
    ),
    Scenario(
        scenario_id="B05-over-budget-retry",
        category="计划质量",
        description="首次超预算，带反馈重试后落入预算",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (
                        itinerary_payload(hotel_yuan=1500),
                        itinerary_payload(),
                    ),
                },
            ),
        ),
        verify=_verify_b05,
    ),
    Scenario(
        scenario_id="B06-plan-persistent-failure",
        category="计划质量",
        description="连续两次结构非法，计划失败且没有半成品",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (
                        {"city": "杭州"},
                        {"city": "杭州"},
                    ),
                },
            ),
        ),
        verify=_verify_b06,
    ),
    Scenario(
        scenario_id="B07-city-feedback-retry",
        category="计划质量",
        description="城市不一致触发重试，第二次提示词包含校验反馈",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (
                        itinerary_payload(city="苏州"),
                        itinerary_payload(),
                    ),
                },
            ),
        ),
        verify=_verify_b07,
    ),
    Scenario(
        scenario_id="C01-clarify-then-plan",
        category="多轮对话",
        description="先追问日期，补充后合并草稿并生成计划",
        turns=(
            Turn(
                text="我想去杭州旅游三天，预算2000元，喜欢自然风景。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(start=None),
                    ),
                },
            ),
            Turn(
                text="2026年12月2日出发。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
        ),
        verify=_verify_c01,
    ),
    Scenario(
        scenario_id="C02-modify-second-day",
        category="多轮对话",
        description="模型误判整单重排，确定性规则把“第 2 天”收敛为单日",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="把第2天改轻松一点，少走路，多留时间喝茶。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "用户要修改行程"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "full",
                            "affected_days": [],
                            "request_patch": None,
                            "reason": "模型误判为整体重排",
                        },
                    ),
                    "DayPlan": (
                        day_payload(
                            1,
                            names=["西溪国家湿地公园"],
                        ),
                    ),
                },
            ),
        ),
        verify=_verify_c02,
    ),
    Scenario(
        scenario_id="C03-modify-day-with-patch",
        category="多轮对话",
        description="单日重排同时把节奏补丁写回需求",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元，节奏正常。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(pace="normal"),
                    ),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="第2天安排松一点，整体节奏也想放松。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "修改节奏"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "days",
                            "affected_days": [1],
                            "request_patch": {"pace": "relaxed"},
                            "reason": "只重排第 2 天",
                        },
                    ),
                    "DayPlan": (
                        day_payload(
                            1,
                            names=["西溪国家湿地公园"],
                        ),
                    ),
                },
            ),
        ),
        verify=_verify_c03,
    ),
    Scenario(
        scenario_id="C04-full-style-replan",
        category="多轮对话",
        description="整体换节奏时重新查询工具并重排全部天",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元，节奏正常。",
                responses={
                    "TravelRequestDraft": (
                        request_payload(pace="normal"),
                    ),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="整体换成紧凑一点。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "整体换风格"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "full",
                            "affected_days": [],
                            "request_patch": {"pace": "packed"},
                            "reason": "整体重排",
                        },
                    ),
                    "ItineraryDraft": (
                        itinerary_payload(
                            names_by_day=[
                                ["雷峰塔", "浙江省博物馆"],
                                ["河坊街", "西湖"],
                                ["灵隐寺", "西溪国家湿地公园"],
                            ],
                        ),
                    ),
                },
            ),
        ),
        verify=_verify_c04,
    ),
    Scenario(
        scenario_id="C05-budget-only-replan",
        category="多轮对话",
        description="只改预算时复用行程骨架，不重新生成",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="预算改成3000元。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "只改预算"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "budget",
                            "affected_days": [],
                            "request_patch": {"budget_yuan": 3000},
                            "reason": "只改预算",
                        },
                    ),
                },
            ),
        ),
        verify=_verify_c05,
    ),
    Scenario(
        scenario_id="C06-budget-decrease-degraded",
        category="多轮对话",
        description="预算降到低于成本时保留行程并显式超支警告",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="预算改成500元。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "只改预算"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "budget",
                            "affected_days": [],
                            "request_patch": {"budget_yuan": 500},
                            "reason": "只改预算",
                        },
                    ),
                },
            ),
        ),
        verify=_verify_c06,
    ),
    Scenario(
        scenario_id="C07-question-only",
        category="多轮对话",
        description="追问天气只回答，不改行程版本",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="第2天天气怎么样？",
                responses={
                    "IntentDecision": (
                        {"intent": "question", "reason": "询问天气"},
                    ),
                    "AnswerPayload": (
                        {"answer": "第 2 天多云，降水概率 25%，建议带伞。"},
                    ),
                },
            ),
        ),
        verify=_verify_c07,
    ),
    Scenario(
        scenario_id="C08-new-trip-no-overwrite",
        category="多轮对话",
        description="已有行程时提出新目的地，引导新建而不覆盖",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="我想去成都玩3天。",
                responses={
                    "IntentDecision": (
                        {"intent": "new_trip", "reason": "换目的地"},
                    ),
                },
            ),
        ),
        verify=_verify_c08,
    ),
    Scenario(
        scenario_id="C09-unknown-scope",
        category="多轮对话",
        description="影响范围无法判断时追问，不动旧行程",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="改得奇怪一点。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "想修改"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "unknown",
                            "affected_days": [],
                            "request_patch": None,
                            "reason": "无法判断范围",
                        },
                    ),
                },
            ),
        ),
        verify=_verify_c09,
    ),
    Scenario(
        scenario_id="D01-transport-error",
        category="故障恢复",
        description="模型连接失败时一次失败，不做无意义重试",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (
                        _transport_error("模拟断网"),
                    ),
                },
            ),
        ),
        verify=_verify_d01,
    ),
    Scenario(
        scenario_id="D02-replan-failure-keeps-old",
        category="故障恢复",
        description="局部重排连续失败时保留上一版完整行程",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
            Turn(
                text="把第2天改轻松一点。",
                responses={
                    "IntentDecision": (
                        {"intent": "modify_plan", "reason": "修改第 2 天"},
                    ),
                    "ScopeDecision": (
                        {
                            "scope": "days",
                            "affected_days": [1],
                            "request_patch": None,
                            "reason": "只改第 2 天",
                        },
                    ),
                    "DayPlan": (
                        {"bad": "shape"},
                        {"still": "bad"},
                    ),
                },
            ),
        ),
        verify=_verify_d02,
    ),
    Scenario(
        scenario_id="D03-poi-evidence-mismatch",
        category="故障恢复",
        description="景点证据存在但完全不匹配时降级，不伪造坐标",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (itinerary_payload(),),
                },
            ),
        ),
        verify=_verify_d03,
        providers="poi_mismatch",
    ),
    Scenario(
        scenario_id="D04-duplicate-attraction",
        category="故障恢复",
        description="单日重复景点降级为警告，不阻断计划",
        turns=(
            Turn(
                text="2026年12月2日去杭州3天，预算2000元。",
                responses={
                    "TravelRequestDraft": (request_payload(),),
                    "ItineraryDraft": (
                        itinerary_payload(
                            names_by_day=[
                                ["西湖", "西湖"],
                                ["灵隐寺", "西溪国家湿地公园"],
                                ["河坊街", "雷峰塔"],
                            ],
                        ),
                    ),
                },
            ),
        ),
        verify=_verify_d04,
    ),
)
