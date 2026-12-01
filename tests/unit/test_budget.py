from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

import pytest

from travel_agent.domain.budget import compute_budget
from travel_agent.domain.common import GeoPoint
from travel_agent.domain.plan import (
    Attraction,
    DayPlan,
    Hotel,
    ItineraryDraft,
    Meal,
    TransportLeg,
)

START_DATE = date(2026, 12, 1)
MealSlot = Literal["breakfast", "lunch", "dinner", "snack"]


def _attraction(name: str = "西湖", *, ticket_yuan: int = 0) -> Attraction:
    return Attraction(
        name=name,
        location=GeoPoint(longitude=120.15, latitude=30.28),
        ticket_yuan=ticket_yuan,
    )


def _meal(slot: MealSlot, estimated_yuan: int) -> Meal:
    return Meal(slot=slot, name=slot, estimated_yuan=estimated_yuan)


def _day(day_index: int) -> DayPlan:
    return DayPlan(
        date=START_DATE + timedelta(days=day_index),
        day_index=day_index,
    )


def _sample_draft() -> ItineraryDraft:
    return ItineraryDraft(
        city="杭州",
        start_date=START_DATE,
        days=[
            DayPlan(
                date=START_DATE,
                day_index=0,
                attractions=[
                    _attraction(ticket_yuan=50),
                    _attraction("灵隐寺", ticket_yuan=30),
                ],
                meals=[
                    _meal("lunch", 40),
                    _meal("dinner", 60),
                ],
                hotel=Hotel(name="湖畔酒店", estimated_yuan_per_night=300),
                transport=[
                    TransportLeg(
                        mode="transit",
                        from_name="酒店",
                        to_name="西湖",
                        minutes=20,
                        estimated_yuan=10,
                    )
                ],
            ),
            DayPlan(
                date=START_DATE + timedelta(days=1),
                day_index=1,
                attractions=[_attraction()],
                meals=[
                    _meal("lunch", 30),
                    _meal("dinner", 20),
                ],
                transport=[
                    TransportLeg(
                        mode="walk",
                        from_name="酒店",
                        to_name="西湖",
                        minutes=15,
                        estimated_yuan=5,
                    )
                ],
            ),
        ],
    )


def test_compute_budget_sums_each_category() -> None:
    budget = compute_budget(_sample_draft(), 1000)

    assert budget.attractions_yuan == 80
    assert budget.meals_yuan == 150
    assert budget.hotels_yuan == 300
    assert budget.transport_yuan == 15
    assert budget.total_yuan == 545
    assert budget.budget_limit_yuan == 1000
    assert budget.within_budget is True
    assert budget.over_by_yuan == 0


def test_compute_budget_all_zero() -> None:
    draft = ItineraryDraft(
        city="杭州",
        start_date=START_DATE,
        days=[_day(0)],
    )

    budget = compute_budget(draft, 100)

    assert budget.attractions_yuan == 0
    assert budget.meals_yuan == 0
    assert budget.hotels_yuan == 0
    assert budget.transport_yuan == 0
    assert budget.total_yuan == 0
    assert budget.within_budget is True
    assert budget.over_by_yuan == 0


def test_compute_budget_without_hotel() -> None:
    draft = ItineraryDraft(
        city="杭州",
        start_date=START_DATE,
        days=[
            DayPlan(
                date=START_DATE,
                day_index=0,
                attractions=[_attraction(ticket_yuan=60)],
                meals=[_meal("lunch", 40)],
            )
        ],
    )

    budget = compute_budget(draft, 500)

    assert budget.hotels_yuan == 0
    assert budget.total_yuan == 100
    assert budget.within_budget is True


def test_compute_budget_over_limit_reports_difference() -> None:
    budget = compute_budget(_sample_draft(), 500)

    assert budget.total_yuan == 545
    assert budget.within_budget is False
    assert budget.over_by_yuan == 45


def test_compute_budget_exact_limit_counts_as_within() -> None:
    budget = compute_budget(_sample_draft(), 545)

    assert budget.within_budget is True
    assert budget.over_by_yuan == 0


@pytest.mark.parametrize("limit", [0, -1])
def test_compute_budget_rejects_non_positive_limit(limit: int) -> None:
    with pytest.raises(ValueError):
        compute_budget(_sample_draft(), limit)


def test_compute_budget_is_deterministic() -> None:
    first = compute_budget(_sample_draft(), 800)
    second = compute_budget(_sample_draft(), 800)

    assert first == second
