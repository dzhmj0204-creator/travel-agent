from __future__ import annotations

from datetime import date
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, field_validator


class Pace(StrEnum):
    RELAXED = "relaxed"
    NORMAL = "normal"
    PACKED = "packed"


class PreferenceTag(StrEnum):
    NATURE = "自然风景"
    HISTORY = "历史文化"
    FOOD = "美食"
    MUSEUM = "博物馆"
    ARCHITECTURE = "建筑"
    PHOTOGRAPHY = "摄影"
    FAMILY = "亲子"
    SHOPPING = "购物"
    NIGHTLIFE = "夜生活"
    LEISURE = "休闲"


MISSING_FIELD_LABELS: dict[str, str] = {
    "city": "目的地",
    "start_date": "出发日期",
    "days": "旅行天数",
    "budget_yuan": "预算",
}


def _normalize_city(value: object) -> object:
    if not isinstance(value, str):
        return value
    city = value.strip()
    if not city:
        return None
    if city.endswith("市") and len(city) > 1:
        return city[:-1]
    return city


def _normalize_notes(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        note = value.strip()
        return [note] if note else []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError("notes 必须是字符串或字符串列表")


class TravelRequestDraft(BaseModel):
    """模型输出入口：允许字段缺失，但禁止未知字段。"""

    model_config = ConfigDict(extra="forbid")

    city: str | None = Field(default=None, description="目的地城市")
    start_date: date | None = Field(default=None, description="出发日期")
    days: int | None = Field(default=None, ge=1, le=30, description="旅行天数")
    budget_yuan: int | None = Field(default=None, gt=0, description="预算，单位元")
    preferences: list[PreferenceTag] = Field(
        default_factory=list,
        description="受控旅行偏好标签",
    )
    pace: Pace | None = Field(default=None, description="旅行节奏")
    notes: list[str] = Field(default_factory=list, description="其他明确要求")

    @field_validator("city", mode="before")
    @classmethod
    def normalize_city(cls, value: object) -> object:
        return _normalize_city(value)

    @field_validator("notes", mode="before")
    @classmethod
    def normalize_notes(cls, value: object) -> list[str]:
        return _normalize_notes(value)


class TravelRequest(BaseModel):
    """校验后、可进入后续规划阶段的严格旅行需求。"""

    model_config = ConfigDict(extra="forbid")

    city: str
    start_date: date
    days: int = Field(ge=1, le=30)
    budget_yuan: int = Field(gt=0)
    preferences: list[PreferenceTag] = Field(default_factory=list)
    pace: Pace = Pace.NORMAL
    notes: list[str] = Field(default_factory=list)

    @field_validator("city", mode="before")
    @classmethod
    def normalize_city(cls, value: object) -> str:
        normalized = _normalize_city(value)
        if not isinstance(normalized, str):
            raise ValueError("city 不能为空")
        return normalized

    @field_validator("notes", mode="before")
    @classmethod
    def normalize_notes(cls, value: object) -> list[str]:
        return _normalize_notes(value)


def missing_required_fields(draft: TravelRequestDraft) -> list[str]:
    missing: list[str] = []
    if not draft.city:
        missing.append("city")
    if draft.start_date is None:
        missing.append("start_date")
    if draft.days is None:
        missing.append("days")
    if draft.budget_yuan is None:
        missing.append("budget_yuan")
    return missing


def build_clarification(missing_fields: list[str]) -> str | None:
    if not missing_fields:
        return None
    labels = [MISSING_FIELD_LABELS[field] for field in missing_fields]
    return f"还需要补充：{'、'.join(labels)}。请告诉我具体信息。"


def to_travel_request(draft: TravelRequestDraft) -> TravelRequest:
    missing = missing_required_fields(draft)
    if missing:
        raise ValueError(f"旅行需求不完整：{', '.join(missing)}")
    if draft.city is None or draft.start_date is None or draft.days is None or draft.budget_yuan is None:
        raise ValueError("旅行需求不完整")

    return TravelRequest(
        city=draft.city,
        start_date=draft.start_date,
        days=draft.days,
        budget_yuan=draft.budget_yuan,
        preferences=draft.preferences,
        pace=draft.pace or Pace.NORMAL,
        notes=draft.notes,
    )
