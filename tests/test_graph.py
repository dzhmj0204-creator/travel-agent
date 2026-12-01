from typing import Any

from datetime import date

from travel_agent.graph.builder import build_request_graph
from travel_agent.graph.nodes.request import make_extract_request_node
from travel_agent.graph.state import create_initial_state
from travel_agent.services.llm import LLMTransportError


class FakeLLM:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        on_token=None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "json_schema": json_schema,
            }
        )
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def invoke(responses: list[dict[str, Any] | Exception], text: str) -> tuple[dict[str, Any], FakeLLM]:
    llm = FakeLLM(responses)
    graph = build_request_graph(llm, max_attempts=2)
    state = graph.invoke(create_initial_state(text))
    return state, llm


def test_complete_request_reaches_ready() -> None:
    state, llm = invoke(
        [
            {
                "city": "成都",
                "start_date": "2026-12-01",
                "days": 4,
                "budget_yuan": 3500,
                "preferences": ["美食", "博物馆"],
                "pace": "normal",
                "notes": [],
            }
        ],
        "10月1日去成都4天，预算3500，喜欢美食和博物馆",
    )

    assert state["status"] == "ready"
    assert state["request"]["city"] == "成都"
    assert state["request"]["preferences"] == ["美食", "博物馆"]
    assert state["trace"] == [
        "extract_request",
        "validate_request",
        "finalize_request",
    ]
    assert len(llm.calls) == 1


def test_missing_date_requests_clarification() -> None:
    state, _ = invoke(
        [
            {
                "city": "杭州",
                "start_date": None,
                "days": 3,
                "budget_yuan": 2000,
                "preferences": ["自然风景"],
                "pace": "relaxed",
                "notes": [],
            }
        ],
        "我想去杭州旅游三天，预算2000元，喜欢自然风景，不想安排太紧凑。",
    )

    assert state["status"] == "needs_clarification"
    assert state["missing_fields"] == ["start_date"]
    assert "出发日期" in state["clarification"]
    assert state["request"] is None
    assert state["trace"][-1] == "ask_clarification"


def test_vague_input_does_not_invent_requirements() -> None:
    state, _ = invoke(
        [
            {
                "city": None,
                "start_date": None,
                "days": None,
                "budget_yuan": None,
                "preferences": [],
                "pace": None,
                "notes": [],
            }
        ],
        "我想出去玩",
    )

    assert state["status"] == "needs_clarification"
    assert state["missing_fields"] == [
        "city",
        "start_date",
        "days",
        "budget_yuan",
    ]
    assert state["draft"]["city"] is None
    assert state["draft"]["days"] is None


def test_validation_failure_is_retried_once() -> None:
    state, llm = invoke(
        [
            {"city": "杭州", "days": "三天"},
            {
                "city": "杭州",
                "start_date": "2026-12-05",
                "days": 3,
                "budget_yuan": 2000,
                "preferences": ["自然风景"],
                "pace": "relaxed",
                "notes": [],
            },
        ],
        "下周五去杭州三天，预算两千",
    )

    assert state["status"] == "ready"
    assert len(llm.calls) == 2
    assert "上一次输出未通过校验" in llm.calls[1]["user_prompt"]
    assert state["errors"]


def test_two_validation_failures_end_in_failed_state() -> None:
    state, llm = invoke(
        [
            {"city": "杭州", "days": "三天"},
            {"city": "杭州", "days": "四天"},
        ],
        "去杭州玩几天",
    )

    assert state["status"] == "failed"
    assert len(llm.calls) == 2
    assert state["trace"][-1] == "failed"
    assert "连续 2 次" in state["errors"][-1]


def test_transport_failure_is_not_retried() -> None:
    state, llm = invoke(
        [LLMTransportError("connection refused")],
        "去杭州玩三天",
    )

    assert state["status"] == "failed"
    assert len(llm.calls) == 1
    assert "模型连接失败" in state["errors"][-1]


def test_relative_date_reference_is_in_system_prompt() -> None:
    llm = FakeLLM(
        [
            {
                "city": "杭州",
                "start_date": None,
                "days": 3,
                "budget_yuan": 2000,
                "preferences": ["自然风景"],
                "pace": None,
                "notes": [],
            }
        ]
    )
    node = make_extract_request_node(
        llm,
        max_attempts=1,
        today=date(2026, 11, 26),
    )

    node(create_initial_state("下周五去杭州三天，预算两千"))

    system_prompt = llm.calls[0]["system_prompt"]
    assert "下周五：2026-12-04" in system_prompt
    assert "不要自行心算" in system_prompt
