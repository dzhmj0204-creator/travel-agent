from __future__ import annotations

from typing import Any

from travel_agent.services.llm import LLMError
from travel_agent.services.summary import (
    FALLBACK_PREFIX,
    Summarizer,
    SummaryPolicy,
    should_summarize,
)


class FakeLLM:
    """记录调用参数的离线模型替身。"""

    def __init__(
        self,
        response: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response
        self.error = error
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
        if self.error is not None:
            raise self.error
        if self.response is None:
            raise AssertionError("未配置 FakeLLM 返回值")
        return self.response


def _messages(count: int) -> list[dict[str, Any]]:
    return [
        {"role": "user", "content": f"消息{index}"}
        for index in range(count)
    ]


def test_should_summarize_respects_threshold_boundary() -> None:
    policy = SummaryPolicy()

    assert should_summarize(20, policy) is False
    assert should_summarize(21, policy) is True


def test_below_threshold_does_not_call_llm() -> None:
    fake_llm = FakeLLM(
        response={"summary": "不应被使用", "must_keep": []}
    )
    summarizer = Summarizer(fake_llm, SummaryPolicy())

    result = summarizer.summarize(_messages(20))

    assert result == ""
    assert fake_llm.calls == []


def test_reaching_threshold_calls_llm_once() -> None:
    fake_llm = FakeLLM(
        response={
            "summary": "用户计划去杭州三天，预算三千元。",
            "must_keep": ["杭州", "三天", "三千元"],
        }
    )
    policy = SummaryPolicy(trigger_messages=4, keep_recent=2)
    summarizer = Summarizer(fake_llm, policy)

    result = summarizer.summarize(_messages(5))

    assert result == "用户计划去杭州三天，预算三千元。"
    assert len(fake_llm.calls) == 1
    call = fake_llm.calls[0]
    assert "消息0" in call["user_prompt"]
    assert "消息3" not in call["user_prompt"]
    assert "消息4" not in call["user_prompt"]
    assert "目的地" in call["system_prompt"]
    assert "预算" in call["system_prompt"]
    assert call["json_schema"]["required"] == ["summary", "must_keep"]


def test_llm_error_uses_fallback_summary() -> None:
    fake_llm = FakeLLM(error=LLMError("模型不可用"))
    policy = SummaryPolicy(trigger_messages=4, keep_recent=1)
    summarizer = Summarizer(fake_llm, policy)

    result = summarizer.summarize(_messages(6))

    assert result.startswith(FALLBACK_PREFIX)
    assert "消息0" in result
    assert "消息4" in result
    assert len(result) <= len(FALLBACK_PREFIX) + 400


def test_invalid_llm_payload_uses_fallback_summary() -> None:
    fake_llm = FakeLLM(response={"summary": 123, "must_keep": []})
    policy = SummaryPolicy(trigger_messages=4, keep_recent=2)
    summarizer = Summarizer(fake_llm, policy)

    result = summarizer.summarize(_messages(5))

    assert result.startswith(FALLBACK_PREFIX)


def test_not_enough_messages_for_early_window_returns_empty() -> None:
    fake_llm = FakeLLM(
        response={"summary": "不应被使用", "must_keep": []}
    )
    policy = SummaryPolicy(trigger_messages=4, keep_recent=6)
    summarizer = Summarizer(fake_llm, policy)

    result = summarizer.summarize(_messages(5))

    assert result == ""
    assert fake_llm.calls == []
