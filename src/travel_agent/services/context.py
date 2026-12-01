from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


_CJK_CHAR_PATTERN = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\U00020000-\U0002ffff]"
)
_CJK_RUN_PATTERN = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002ffff]+"
)
_WORD_PATTERN = re.compile(r"[a-z0-9]+(?:['_-][a-z0-9]+)*")

SECTION_ROLE = "[Role & Policies]"
SECTION_TASK = "[Task]"
SECTION_CONSTRAINTS = "[Constraints]"
SECTION_CONTEXT = "[Context]"
SECTION_EVIDENCE = "[Evidence]"
SECTION_OUTPUT = "[Output]"
OUTPUT_INSTRUCTION = "基于以上信息输出，不超过20字。"


def estimate_tokens(text: str) -> int:
    """估算文本 token 数：中日韩字符按字计，其他按空白分词后每词 1.3。"""
    if not text:
        return 0
    cjk_count = len(_CJK_CHAR_PATTERN.findall(text))
    non_cjk_text = _CJK_CHAR_PATTERN.sub(" ", text)
    word_count = len(non_cjk_text.split())
    return math.ceil(cjk_count + word_count * 13 / 10)


def count_tokens(text: str) -> int:
    """estimate_tokens 的语义化别名，供上下文预算调用方使用。"""
    return estimate_tokens(text)


def _keywords(text: str) -> set[str]:
    """提取中文 2-gram 与英文单词集合，作为重叠度计算特征。"""
    keywords: set[str] = set()
    for run in _CJK_RUN_PATTERN.findall(text):
        keywords.update(run[index : index + 2] for index in range(len(run) - 1))
    keywords.update(_WORD_PATTERN.findall(text.lower()))
    return keywords


def keyword_overlap(left: str, right: str) -> float:
    """计算两段文本中文 2-gram 与英文单词集合的 Jaccard 重叠度。"""
    left_keywords = _keywords(left)
    right_keywords = _keywords(right)
    if not left_keywords or not right_keywords:
        return 0.0
    return len(left_keywords & right_keywords) / len(left_keywords | right_keywords)


@dataclass(frozen=True)
class _Candidate:
    """待打分排序的可丢弃上下文条目。"""

    kind: str
    index: int
    score: float


class ContextBundle(BaseModel):
    """一次上下文拼装的结果与预算使用情况。"""

    model_config = ConfigDict(extra="forbid")

    text: str
    used_tokens: int = Field(ge=0)
    dropped_items: int = Field(ge=0)


class ContextBuilder:
    """按固定分区顺序拼装上下文，并在预算内贪心保留高价值条目。"""

    def __init__(
        self,
        max_tokens: int = 3000,
        reserve_ratio: float = 0.2,
        relevance_weight: float = 0.7,
        recency_weight: float = 0.3,
    ) -> None:
        """校验上下文预算比例与打分权重。"""
        if not 0.0 <= reserve_ratio <= 1.0:
            raise ValueError("reserve_ratio 必须位于 0 到 1 之间")
        if abs(relevance_weight + recency_weight - 1.0) > 1e-6:
            raise ValueError("relevance_weight 与 recency_weight 之和必须为 1.0")
        self.max_tokens = max_tokens
        self.reserve_ratio = reserve_ratio
        self.relevance_weight = relevance_weight
        self.recency_weight = recency_weight

    def build(
        self,
        *,
        task: str,
        system_instructions: str | None = None,
        summary: str | None = None,
        profile_notes: list[str] | None = None,
        recent_messages: list[dict[str, Any]] | None = None,
        evidence: list[str] | None = None,
    ) -> ContextBundle:
        """拼装分区上下文，硬保留角色、任务、摘要与长期偏好。"""
        hard_blocks = self._hard_blocks(
            task=task,
            system_instructions=system_instructions,
            summary=summary,
            profile_notes=profile_notes,
        )
        messages = _format_messages(recent_messages or [])
        evidence_items = _clean_items(evidence or [])
        candidates = self._score_candidates(
            task=task,
            messages=messages,
            evidence=evidence_items,
        )
        budget = max(0, int(self.max_tokens * (1.0 - self.reserve_ratio)))
        selected_messages: set[int] = set()
        selected_evidence: set[int] = set()
        dropped_items = 0

        for candidate in sorted(
            candidates,
            key=lambda item: item.score,
            reverse=True,
        ):
            tentative_messages = set(selected_messages)
            tentative_evidence = set(selected_evidence)
            if candidate.kind == "message":
                tentative_messages.add(candidate.index)
            else:
                tentative_evidence.add(candidate.index)
            tentative_text = _join_blocks(
                self._compose(
                    hard_blocks=hard_blocks,
                    messages=messages,
                    evidence=evidence_items,
                    message_indices=tentative_messages,
                    evidence_indices=tentative_evidence,
                )
            )
            if estimate_tokens(tentative_text) <= budget:
                selected_messages = tentative_messages
                selected_evidence = tentative_evidence
            else:
                dropped_items += 1

        text = _join_blocks(
            self._compose(
                hard_blocks=hard_blocks,
                messages=messages,
                evidence=evidence_items,
                message_indices=selected_messages,
                evidence_indices=selected_evidence,
            )
        )
        return ContextBundle(
            text=text,
            used_tokens=estimate_tokens(text),
            dropped_items=dropped_items,
        )

    @staticmethod
    def _hard_blocks(
        *,
        task: str,
        system_instructions: str | None,
        summary: str | None,
        profile_notes: list[str] | None,
    ) -> list[str]:
        """生成永不丢弃的固定优先级分区。"""
        blocks: list[str] = []
        if system_instructions and system_instructions.strip():
            blocks.append(_section(SECTION_ROLE, system_instructions.strip()))
        blocks.append(_section(SECTION_TASK, task))

        constraint_lines: list[str] = []
        if summary and summary.strip():
            constraint_lines.append(f"摘要：{summary.strip()}")
        for note in profile_notes or []:
            cleaned = note.strip()
            if cleaned:
                constraint_lines.append(f"- {cleaned}")
        if constraint_lines:
            blocks.append(
                _section(SECTION_CONSTRAINTS, "\n".join(constraint_lines))
            )
        return blocks

    @staticmethod
    def _compose(
        *,
        hard_blocks: Sequence[str],
        messages: Sequence[str],
        evidence: Sequence[str],
        message_indices: set[int],
        evidence_indices: set[int],
    ) -> list[str]:
        """按固定顺序组合所有分区。"""
        blocks = list(hard_blocks)
        if message_indices:
            blocks.append(
                _section(
                    SECTION_CONTEXT,
                    "\n".join(messages[index] for index in sorted(message_indices)),
                )
            )
        if evidence_indices:
            blocks.append(
                _section(
                    SECTION_EVIDENCE,
                    "\n".join(evidence[index] for index in sorted(evidence_indices)),
                )
            )
        blocks.append(_section(SECTION_OUTPUT, OUTPUT_INSTRUCTION))
        return blocks

    def _score_candidates(
        self,
        *,
        task: str,
        messages: Sequence[str],
        evidence: Sequence[str],
    ) -> list[_Candidate]:
        """为一轮消息与证据分别计算相关性和新近度得分。"""
        return [
            *self._score_group(task=task, items=messages, kind="message"),
            *self._score_group(task=task, items=evidence, kind="evidence"),
        ]

    def _score_group(
        self,
        *,
        task: str,
        items: Sequence[str],
        kind: str,
    ) -> list[_Candidate]:
        """按列表位置线性归一化新近度，并融合关键词重叠度。"""
        total = len(items)
        candidates: list[_Candidate] = []
        for index, text in enumerate(items):
            relevance = keyword_overlap(task, text)
            recency = 1.0 if total <= 1 else index / (total - 1)
            score = (
                self.relevance_weight * relevance
                + self.recency_weight * recency
            )
            candidates.append(
                _Candidate(kind=kind, index=index, score=score)
            )
        return candidates


def _format_messages(messages: Sequence[dict[str, Any]]) -> list[str]:
    """把消息字典格式化为 role: content。"""
    formatted: list[str] = []
    for message in messages:
        role = str(message.get("role", "unknown"))
        content = str(message.get("content", ""))
        formatted.append(f"{role}: {content}")
    return formatted


def _clean_items(items: Sequence[str]) -> list[str]:
    """清理证据条目中的空白并丢弃空字符串。"""
    cleaned: list[str] = []
    for item in items:
        text = item.strip()
        if text:
            cleaned.append(text)
    return cleaned


def _section(title: str, body: str) -> str:
    """生成带固定标题的上下文分区。"""
    return f"{title}\n{body}"


def _join_blocks(blocks: Sequence[str]) -> str:
    """用空行连接分区，形成最终上下文文本。"""
    return "\n\n".join(block for block in blocks if block)
