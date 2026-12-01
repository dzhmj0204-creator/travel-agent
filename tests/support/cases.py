from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RequestCase:
    case_id: str
    text: str
    expected_status: str
    expected_missing: tuple[str, ...]


REQUEST_CASES: tuple[RequestCase, ...] = (
    RequestCase(
        case_id="complete_fixed_date",
        text="2026年12月1日去成都4天，预算3500元，喜欢美食和博物馆，节奏正常。",
        expected_status="ready",
        expected_missing=(),
    ),
    RequestCase(
        case_id="missing_start_date",
        text="我想去杭州旅游三天，预算2000元，喜欢自然风景，不想安排太紧凑。",
        expected_status="needs_clarification",
        expected_missing=("start_date",),
    ),
    RequestCase(
        case_id="vague_request",
        text="我想出去玩。",
        expected_status="needs_clarification",
        expected_missing=("city", "start_date", "days", "budget_yuan"),
    ),
    RequestCase(
        case_id="relative_date",
        text="下周五去杭州三天，预算两千元，喜欢自然风景。",
        expected_status="ready",
        expected_missing=(),
    ),
    RequestCase(
        case_id="chinese_budget",
        text="12月20日去苏州两天，预算两千，想看看园林和老街。",
        expected_status="ready",
        expected_missing=(),
    ),
    RequestCase(
        case_id="days_out_of_range",
        text="去北京玩40天，预算一万。",
        expected_status="failed",
        expected_missing=(),
    ),
)
