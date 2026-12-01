from datetime import date

import pytest
from pydantic import ValidationError

from travel_agent.domain.request import (
    Pace,
    PreferenceTag,
    TravelRequest,
    TravelRequestDraft,
    build_clarification,
    missing_required_fields,
    to_travel_request,
)


def test_missing_fields_follow_priority_order() -> None:
    draft = TravelRequestDraft(
        city="杭州",
        days=3,
        budget_yuan=2000,
        preferences=[PreferenceTag.NATURE],
        pace=Pace.RELAXED,
    )

    assert missing_required_fields(draft) == ["start_date"]
    assert build_clarification(["start_date"]) == (
        "还需要补充：出发日期。请告诉我具体信息。"
    )


def test_city_suffix_is_removed() -> None:
    draft = TravelRequestDraft(city="杭州市")
    assert draft.city == "杭州"


def test_invalid_days_and_budget_are_rejected() -> None:
    with pytest.raises(ValidationError):
        TravelRequestDraft(days=0)
    with pytest.raises(ValidationError):
        TravelRequestDraft(budget_yuan=0)


def test_unknown_preference_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TravelRequestDraft.model_validate({"preferences": ["natural scenery"]})


def test_strict_request_applies_defaults() -> None:
    draft = TravelRequestDraft(
        city="成都",
        start_date=date(2026, 12, 1),
        days=4,
        budget_yuan=3500,
    )

    request = to_travel_request(draft)

    assert request.preferences == []
    assert request.pace == Pace.NORMAL
    assert request.start_date == date(2026, 12, 1)


def test_strict_request_requires_all_required_fields() -> None:
    with pytest.raises(ValidationError):
        TravelRequest(
            city="成都",
            days=4,
            budget_yuan=3500,
        )


def test_draft_schema_contains_controlled_preference_values() -> None:
    schema = TravelRequestDraft.model_json_schema()
    preference_schema = schema["$defs"]["PreferenceTag"]

    assert "自然风景" in preference_schema["enum"]
    assert "美食" in preference_schema["enum"]
