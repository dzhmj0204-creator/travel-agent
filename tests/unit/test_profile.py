from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from travel_agent.domain.request import PreferenceTag
from travel_agent.services.profile import (
    InMemoryProfileStore,
    UserProfile,
    merge_notes,
    merge_preferences,
)


def _profile() -> UserProfile:
    return UserProfile(
        user_id="u-001",
        preferences=[PreferenceTag.FOOD, PreferenceTag.NATURE],
        notes=["不吃辣", "偏好市中心住宿"],
        updated_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
    )


def test_upsert_and_get_roundtrip() -> None:
    store = InMemoryProfileStore()
    profile = _profile()

    store.upsert(profile)
    loaded = store.get("u-001")

    assert loaded == profile
    assert store.get("missing") is None


def test_get_returns_isolated_copy() -> None:
    store = InMemoryProfileStore()
    store.upsert(_profile())

    loaded = store.get("u-001")
    assert loaded is not None
    loaded.preferences.append(PreferenceTag.SHOPPING)
    loaded.notes.append("新增备注")

    reloaded = store.get("u-001")
    assert reloaded is not None
    assert PreferenceTag.SHOPPING not in reloaded.preferences
    assert "新增备注" not in reloaded.notes


def test_merge_preferences_deduplicates_and_keeps_order() -> None:
    existing = [PreferenceTag.FOOD, PreferenceTag.NATURE]
    new = [PreferenceTag.NATURE, PreferenceTag.MUSEUM, PreferenceTag.FOOD]

    merged = merge_preferences(existing, new)

    assert merged == [
        PreferenceTag.FOOD,
        PreferenceTag.NATURE,
        PreferenceTag.MUSEUM,
    ]


def test_merge_notes_ignores_blank_and_duplicate_values() -> None:
    existing = [" 不吃辣 ", "偏好市中心住宿"]
    new = ["不吃辣", "   ", "预算优先", "偏好市中心住宿"]

    merged = merge_notes(existing, new)

    assert merged == ["不吃辣", "偏好市中心住宿", "预算优先"]


def test_user_profile_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        UserProfile(
            user_id="u-001",
            updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            unknown_field="x",
        )
