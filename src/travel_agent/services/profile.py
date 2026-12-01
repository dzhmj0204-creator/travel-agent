from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from travel_agent.domain.request import PreferenceTag


class UserProfile(BaseModel):
    """跨会话保存的用户长期偏好档案。"""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1)
    preferences: list[PreferenceTag] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    updated_at: datetime


@runtime_checkable
class ProfileStore(Protocol):
    """用户偏好档案的存取协议。"""

    def get(self, user_id: str) -> UserProfile | None:
        """按用户标识读取档案，不存在时返回 None。"""

    def upsert(self, profile: UserProfile) -> None:
        """按 user_id 新增或覆盖档案。"""


class InMemoryProfileStore:
    """基于字典的档案存储，读写均使用深拷贝隔离内部状态。"""

    def __init__(self) -> None:
        """初始化空档案表。"""
        self._profiles: dict[str, UserProfile] = {}

    def get(self, user_id: str) -> UserProfile | None:
        """返回档案副本，避免调用方修改内部状态。"""
        profile = self._profiles.get(user_id)
        if profile is None:
            return None
        return profile.model_copy(deep=True)

    def upsert(self, profile: UserProfile) -> None:
        """保存档案副本，避免调用方后续修改影响存储。"""
        self._profiles[profile.user_id] = profile.model_copy(deep=True)


def merge_preferences(
    existing: list[PreferenceTag],
    new: list[PreferenceTag],
) -> list[PreferenceTag]:
    """按首次出现顺序去重合并偏好标签。"""
    merged: list[PreferenceTag] = []
    seen: set[PreferenceTag] = set()
    for tag in [*existing, *new]:
        if tag not in seen:
            seen.add(tag)
            merged.append(tag)
    return merged


def merge_notes(existing: list[str], new: list[str]) -> list[str]:
    """清理空白后按首次出现顺序去重合并备注。"""
    merged: list[str] = []
    seen: set[str] = set()
    for note in [*existing, *new]:
        cleaned = note.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            merged.append(cleaned)
    return merged
