from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

import pytest
from pydantic import ValidationError

from travel_agent.domain.budget import compute_budget
from travel_agent.domain.common import GeoPoint
from travel_agent.domain.plan import (
    Attraction,
    DayPlan,
    Hotel,
    ItineraryDraft,
    Meal,
    TransportLeg,
    TripPlan,
)
from travel_agent.domain.request import TravelRequest
from travel_agent.domain.validators import (
    Issue,
    has_errors,
    validate_itinerary,
    validate_plan,
)

START_DATE = date(2026, 12, 1)
MealSlot = Literal["breakfast", "lunch", "dinner", "snack"]

ALL_CODES = {
    "E_CITY_MISMATCH",
    "E_DAYS_MISMATCH",
    "E_START_DATE_MISMATCH",
    "E_DAY_EMPTY",
    "E_DAY_TOO_PACKED",
    "E_DAY_OVERLOADED",
    "W_MISSING_LOCATION",
    "W_DUPLICATE_ATTRACTION",
    "W_NO_MEAL",
}


def _attraction(
    name: str = "西湖",
    *,
    has_location: bool = True,
    visit_minutes: int = 90,
    ticket_yuan: int = 0,
) -> Attraction:
    location = GeoPoint(longitude=120.15, latitude=30.28) if has_location else None
    return Attraction(
        name=name,
        location=location,
        visit_minutes=visit_minutes,
        ticket_yuan=ticket_yuan,
    )


def _meal(slot: MealSlot, estimated_yuan: int = 50) -> Meal:
    return Meal(slot=slot, name=slot, estimated_yuan=estimated_yuan)


def _day(
    day_index: int,
    *,
    start_date: date = START_DATE,
    attractions: list[Attraction] | None = None,
    meals: list[Meal] | None = None,
    hotel: Hotel | None = None,
    transport: list[TransportLeg] | None = None,
) -> DayPlan:
    return DayPlan(
        date=start_date + timedelta(days=day_index),
        day_index=day_index,
        attractions=attractions if attractions is not None else [_attraction()],
        meals=(
            meals
            if meals is not None
            else [_meal("lunch"), _meal("dinner")]
        ),
        hotel=hotel,
        transport=transport if transport is not None else [],
    )


def _draft(
    *,
    city: str = "杭州",
    start_date: date = START_DATE,
    days: list[DayPlan] | None = None,
) -> ItineraryDraft:
    return ItineraryDraft(
        city=city,
        start_date=start_date,
        days=days if days is not None else [_day(0, start_date=start_date)],
    )


def _request(
    *,
    city: str = "杭州",
    start_date: date = START_DATE,
    days: int = 1,
    budget_yuan: int = 5000,
) -> TravelRequest:
    return TravelRequest(
        city=city,
        start_date=start_date,
        days=days,
        budget_yuan=budget_yuan,
    )


def _trip_plan(draft: ItineraryDraft, budget_limit_yuan: int) -> TripPlan:
    return TripPlan(
        plan_id="plan-1",
        city=draft.city,
        start_date=draft.start_date,
        days=draft.days,
        overall_suggestions=draft.overall_suggestions,
        budget=compute_budget(draft, budget_limit_yuan),
    )


def test_valid_itinerary_has_no_issues() -> None:
    assert validate_itinerary(_draft(), _request()) == []


def test_city_mismatch() -> None:
    issues = validate_itinerary(_draft(city="苏州"), _request())

    assert [issue.code for issue in issues] == ["E_CITY_MISMATCH"]
    assert issues[0].field_path == "city"
    assert issues[0].level == "error"


def test_days_mismatch() -> None:
    draft = _draft(days=[_day(0), _day(1)])
    issues = validate_itinerary(draft, _request(days=1))

    assert [issue.code for issue in issues] == ["E_DAYS_MISMATCH"]
    assert issues[0].field_path == "days"


def test_start_date_mismatch() -> None:
    other_start = date(2026, 12, 2)
    draft = _draft(start_date=other_start, days=[_day(0, start_date=other_start)])
    issues = validate_itinerary(draft, _request())

    assert [issue.code for issue in issues] == ["E_START_DATE_MISMATCH"]
    assert issues[0].field_path == "start_date"


def test_empty_day_reports_each_day() -> None:
    draft = _draft(days=[_day(0, attractions=[]), _day(1, attractions=[])])
    issues = validate_itinerary(draft, _request(days=2))

    empty = [issue for issue in issues if issue.code == "E_DAY_EMPTY"]
    assert [issue.field_path for issue in empty] == [
        "days[0].attractions",
        "days[1].attractions",
    ]


@pytest.mark.parametrize(
    ("attraction_count", "expected_codes"),
    [
        (4, []),
        (5, ["E_DAY_TOO_PACKED"]),
    ],
)
def test_attraction_density_boundary(
    attraction_count: int,
    expected_codes: list[str],
) -> None:
    attractions = [
        _attraction(f"景点{i}", visit_minutes=60) for i in range(attraction_count)
    ]
    issues = validate_itinerary(
        _draft(days=[_day(0, attractions=attractions)]),
        _request(),
    )

    assert [issue.code for issue in issues] == expected_codes


@pytest.mark.parametrize(
    ("transport_minutes", "expected_codes"),
    [
        (120, []),
        (121, ["E_DAY_OVERLOADED"]),
    ],
)
def test_day_minutes_boundary(
    transport_minutes: int,
    expected_codes: list[str],
) -> None:
    draft = _draft(
        days=[
            _day(
                0,
                attractions=[
                    _attraction("西湖", visit_minutes=300),
                    _attraction("灵隐寺", visit_minutes=300),
                ],
                transport=[
                    TransportLeg(
                        mode="transit",
                        from_name="西湖",
                        to_name="灵隐寺",
                        minutes=transport_minutes,
                        estimated_yuan=5,
                    )
                ],
            )
        ]
    )
    issues = validate_itinerary(draft, _request())

    assert [issue.code for issue in issues] == expected_codes


def test_missing_location_warning() -> None:
    draft = _draft(
        days=[
            _day(
                0,
                attractions=[
                    _attraction("西湖"),
                    _attraction("灵隐寺", has_location=False),
                ],
            )
        ]
    )
    issues = validate_itinerary(draft, _request())

    assert [issue.code for issue in issues] == ["W_MISSING_LOCATION"]
    assert issues[0].level == "warning"
    assert issues[0].field_path == "days[0].attractions[1].location"


def test_duplicate_attraction_within_same_day() -> None:
    draft = _draft(
        days=[
            _day(
                0,
                attractions=[
                    _attraction("西湖"),
                    _attraction("灵隐寺"),
                    _attraction("西湖"),
                ],
            )
        ]
    )
    issues = validate_itinerary(draft, _request())

    assert [issue.code for issue in issues] == ["W_DUPLICATE_ATTRACTION"]
    assert issues[0].field_path == "days[0].attractions"
    assert "西湖" in issues[0].message


def test_same_attraction_on_different_days_is_allowed() -> None:
    draft = _draft(
        days=[
            _day(0, attractions=[_attraction("西湖")]),
            _day(1, attractions=[_attraction("西湖")]),
        ]
    )
    issues = validate_itinerary(draft, _request(days=2))

    assert all(issue.code != "W_DUPLICATE_ATTRACTION" for issue in issues)


def test_no_meal_reports_missing_meals_once_per_day() -> None:
    draft = _draft(days=[_day(0, meals=[_meal("breakfast")])])
    issues = validate_itinerary(draft, _request())

    meal_issues = [issue for issue in issues if issue.code == "W_NO_MEAL"]
    assert len(meal_issues) == 1
    assert meal_issues[0].field_path == "days[0].meals"
    assert "午餐" in meal_issues[0].message
    assert "晚餐" in meal_issues[0].message


def test_no_meal_reports_only_the_missing_slot() -> None:
    draft = _draft(
        days=[_day(0, meals=[_meal("breakfast"), _meal("lunch")])],
    )
    issues = validate_itinerary(draft, _request())

    meal_issues = [issue for issue in issues if issue.code == "W_NO_MEAL"]
    assert len(meal_issues) == 1
    assert "晚餐" in meal_issues[0].message
    assert "午餐" not in meal_issues[0].message


def test_every_rule_code_can_fire_together() -> None:
    other_start = date(2026, 12, 2)
    draft = _draft(
        city="苏州",
        start_date=other_start,
        days=[
            _day(0, start_date=other_start, attractions=[], meals=[]),
            _day(
                1,
                start_date=other_start,
                attractions=[
                    _attraction("西湖", visit_minutes=300),
                    _attraction("西湖", visit_minutes=300),
                    _attraction("灵隐寺", has_location=False, visit_minutes=300),
                    _attraction("雷峰塔", visit_minutes=300),
                    _attraction("西溪湿地", visit_minutes=400),
                ],
            ),
        ],
    )
    issues = validate_itinerary(draft, _request(days=1))

    assert {issue.code for issue in issues} == ALL_CODES
    assert has_errors(issues) is True
    assert all(issue.field_path.startswith(("city", "days", "start_date")) for issue in issues)


def test_issue_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        Issue(
            level="error",
            code="E_CITY_MISMATCH",
            field_path="city",
            message="城市不一致",
            extra_field="不允许",
        )


def test_validate_plan_flags_over_budget() -> None:
    draft = _draft(
        days=[
            _day(
                0,
                attractions=[
                    _attraction("西湖", visit_minutes=60, ticket_yuan=100)
                ],
                meals=[_meal("lunch", 50), _meal("dinner", 50)],
                hotel=Hotel(name="湖畔酒店", estimated_yuan_per_night=300),
                transport=[
                    TransportLeg(
                        mode="walk",
                        from_name="酒店",
                        to_name="西湖",
                        minutes=10,
                        estimated_yuan=20,
                    )
                ],
            )
        ]
    )
    plan = _trip_plan(draft, 500)
    issues = validate_plan(plan, _request())

    assert [issue.code for issue in issues] == ["E_OVER_BUDGET"]
    assert issues[0].field_path == "budget.total_yuan"
    assert "20" in issues[0].message
    assert has_errors(issues) is True


def test_validate_plan_within_budget_has_no_budget_issue() -> None:
    draft = _draft(
        days=[
            _day(
                0,
                attractions=[_attraction("西湖", visit_minutes=60)],
                meals=[_meal("lunch", 50), _meal("dinner", 50)],
            )
        ]
    )
    plan = _trip_plan(draft, 5000)
    issues = validate_plan(plan, _request())

    assert all(issue.code != "E_OVER_BUDGET" for issue in issues)
    assert has_errors(issues) is False


def test_validate_plan_reuses_itinerary_rules() -> None:
    plan = _trip_plan(_draft(city="苏州"), 5000)
    issues = validate_plan(plan, _request())

    assert [issue.code for issue in issues] == ["E_CITY_MISMATCH"]


def test_has_errors_only_counts_error_level() -> None:
    warnings = [
        Issue(
            level="warning",
            code="W_NO_MEAL",
            field_path="days[0].meals",
            message="缺少午餐",
        )
    ]
    errors = [
        *warnings,
        Issue(
            level="error",
            code="E_DAY_EMPTY",
            field_path="days[0].attractions",
            message="当天没有景点",
        ),
    ]

    assert has_errors(warnings) is False
    assert has_errors(errors) is True
    assert has_errors([]) is False
