from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from travel_agent.domain.request import Pace, PreferenceTag


class ConversationMessage(BaseModel):
    """一轮可持久化的对话消息。"""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1)
    kind: str = "text"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class IntentDecision(BaseModel):
    """R1：当前消息属于哪一类交互。"""

    model_config = ConfigDict(extra="forbid")

    intent: Literal[
        "new_trip",
        "modify_plan",
        "question",
        "clarification_answer",
        "unknown",
    ]
    reason: str = ""


class RequestPatch(BaseModel):
    """对现有旅行需求的局部修改；未出现的字段保持不变。"""

    model_config = ConfigDict(extra="forbid")

    city: str | None = Field(default=None, min_length=1)
    start_date: str | None = None
    days: int | None = Field(default=None, ge=1, le=30)
    budget_yuan: int | None = Field(default=None, gt=0)
    preferences: list[PreferenceTag] | None = None
    pace: Pace | None = None
    notes: list[str] | None = None


class ScopeDecision(BaseModel):
    """R2：修改会影响哪些天，以及是否需要整单重排。"""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["days", "full", "budget", "unknown"]
    affected_days: list[int] = Field(default_factory=list)
    request_patch: RequestPatch | None = None
    reason: str = ""


class AnswerPayload(BaseModel):
    """针对行程追问的自然语言回答。"""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1)
