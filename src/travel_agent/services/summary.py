from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from travel_agent.services.llm import LLMClient, LLMError


FALLBACK_PREFIX = "[降级摘要]"
MAX_FALLBACK_CHARS = 400

SUMMARY_SYSTEM_PROMPT = (
    "你是旅行规划对话的滚动摘要器。请把早期对话压缩成后续规划可直接使用的事实摘要，"
    "必须保留目的地、出发日期、旅行天数、预算和硬性偏好；不得编造对话中没有的信息。"
)
SUMMARY_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "must_keep": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["summary", "must_keep"],
    "additionalProperties": False,
}


class SummaryPolicy(BaseModel):
    """定义滚动摘要的触发消息数与保留的最近消息数。"""

    trigger_messages: int = Field(default=20, ge=4)
    keep_recent: int = Field(default=6, ge=1)


def should_summarize(message_count: int, policy: SummaryPolicy) -> bool:
    """判断消息数量是否严格超过摘要触发阈值。"""
    return message_count > policy.trigger_messages


class Summarizer:
    """把早期对话压缩为滚动摘要，模型失败时使用确定性降级文本。"""

    def __init__(self, llm: LLMClient, policy: SummaryPolicy) -> None:
        """保存模型客户端与摘要策略。"""
        self.llm = llm
        self.policy = policy

    def summarize(self, messages: list[dict[str, Any]]) -> str:
        """摘要除最近消息之外的早期对话内容。"""
        if not should_summarize(len(messages), self.policy):
            return ""
        if len(messages) <= self.policy.keep_recent:
            return ""
        early_messages = messages[: len(messages) - self.policy.keep_recent]

        user_prompt = _build_user_prompt(early_messages)
        try:
            payload = self.llm.generate_json(
                system_prompt=SUMMARY_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                json_schema=SUMMARY_JSON_SCHEMA,
            )
            return _extract_summary(payload)
        except (LLMError, KeyError, TypeError, ValueError):
            return _fallback_summary(early_messages)


def _build_user_prompt(messages: list[dict[str, Any]]) -> str:
    """构造要求保留旅行关键事实的摘要提示词。"""
    rendered = _render_messages(messages)
    return (
        "请摘要以下早期旅行对话。\n"
        "必须明确保留：目的地、出发日期、旅行天数、预算、硬性偏好。\n"
        "summary 写简洁摘要；must_keep 列出不能丢失的关键事实。\n\n"
        f"{rendered}"
    )


def _render_messages(messages: list[dict[str, Any]]) -> str:
    """把消息字典渲染为 role: content 的逐行文本。"""
    lines: list[str] = []
    for message in messages:
        role = str(message.get("role", "unknown"))
        content = str(message.get("content", ""))
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _extract_summary(payload: dict[str, Any]) -> str:
    """校验模型返回结构并提取摘要文本。"""
    summary = payload["summary"]
    must_keep = payload["must_keep"]
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("summary 必须是非空字符串")
    if not isinstance(must_keep, list) or not all(
        isinstance(item, str) for item in must_keep
    ):
        raise ValueError("must_keep 必须是字符串列表")
    return summary.strip()


def _fallback_summary(messages: list[dict[str, Any]]) -> str:
    """拼接早期消息并截断到固定长度，保证摘要链路可用。"""
    rendered = _render_messages(messages)
    return f"{FALLBACK_PREFIX}{rendered[:MAX_FALLBACK_CHARS]}"
