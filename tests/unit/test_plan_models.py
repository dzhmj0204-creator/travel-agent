from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from travel_agent.domain.plan import (
    BudgetBreakdown,
    DayPlan,
    ItineraryDraft,
    TripPlan,
)


def _day(index: int, *, day_offset: int | None = None) -> DayPlan:
    offset = index if day_offset is None else day_offset
    return DayPlan(
        date=date(2026, 12, 1) + timedelta(days=offset),
        day_index=index,
        summary=f"第 {index + 1} 天",
    )


def _budget(**overrides: int | bool) -> BudgetBreakdown:
    values: dict[str, int | bool] = {
        "attractions_yuan": 100,
        "meals_yuan": 200,
        "hotels_yuan": 300,
        "transport_yuan": 50,
        "total_yuan": 650,
        "budget_limit_yuan": 1000,
        "within_budget": True,
        "over_by_yuan": 0,
    }
    values.update(overrides)
    return BudgetBreakdown(**values)


def test_valid_draft_passes() -> None:
    draft = ItineraryDraft(
        city="杭州",
        start_date=date(2026, 12, 1),
        days=[_day(0), _day(1)],
    )

    assert len(draft.days) == 2
    assert draft.days[1].date == date(2026, 12, 2)


def test_day_index_must_be_sequential() -> None:
    with pytest.raises(ValidationError):
        ItineraryDraft(
            city="杭州",
            start_date=date(2026, 12, 1),
            days=[_day(0), _day(2)],
        )


def test_dates_must_be_continuous() -> None:
    with pytest.raises(ValidationError):
        ItineraryDraft(
            city="杭州",
            start_date=date(2026, 12, 1),
            days=[_day(0), _day(1, day_offset=5)],
        )


def test_days_cannot_be_empty() -> None:
    with pytest.raises(ValidationError):
        ItineraryDraft(city="杭州", start_date=date(2026, 12, 1), days=[])


def test_budget_total_must_equal_parts() -> None:
    with pytest.raises(ValidationError):
        _budget(total_yuan=999)


def test_over_by_must_be_consistent() -> None:
    with pytest.raises(ValidationError):
        _budget(over_by_yuan=5)


def test_within_budget_flag_must_be_consistent() -> None:
    with pytest.raises(ValidationError):
        _budget(within_budget=False)


def test_trip_plan_assembles_with_defaults() -> None:
    plan = TripPlan(
        plan_id="plan-1",
        city="杭州",
        start_date=date(2026, 12, 1),
        days=[_day(0)],
        budget=_budget(),
    )

    assert plan.plan_version == 1
    assert plan.overall_suggestions == []
