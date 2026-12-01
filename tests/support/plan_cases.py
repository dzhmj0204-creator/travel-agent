from __future__ import annotations

from datetime import date, timedelta
from typing import Any


DEFAULT_START = date(2026, 12, 2)


def attraction(
    name: str,
    *,
    ticket_yuan: int = 50,
    visit_minutes: int = 90,
    location: dict[str, float] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "visit_minutes": visit_minutes,
        "ticket_yuan": ticket_yuan,
        "notes": None,
    }
    if location is not None:
        payload["location"] = location
    return payload


def day(
    index: int,
    *,
    start: date = DEFAULT_START,
    attractions: list[dict[str, Any]] | None = None,
    hotel_yuan: int = 300,
    include_dinner: bool = True,
) -> dict[str, Any]:
    meals = [
        {"slot": "lunch", "name": "本地午餐", "estimated_yuan": 50},
    ]
    if include_dinner:
        meals.append({"slot": "dinner", "name": "本地晚餐", "estimated_yuan": 80})
    return {
        "date": (start + timedelta(days=index)).isoformat(),
        "day_index": index,
        "summary": f"第 {index + 1} 天",
        "attractions": (
            attractions
            if attractions is not None
            else [attraction("西湖"), attraction("灵隐寺")]
        ),
        "meals": meals,
        "hotel": {"name": "西湖边酒店", "estimated_yuan_per_night": hotel_yuan},
        "transport": [],
        "notes": [],
    }


def itinerary(
    *,
    city: str = "杭州",
    start: date = DEFAULT_START,
    days: int = 3,
    hotel_yuan: int = 300,
    attractions_per_day: int = 2,
    include_dinner: bool = True,
) -> dict[str, Any]:
    names = ["西湖", "灵隐寺", "西溪国家湿地公园", "河坊街", "雷峰塔"]
    return {
        "city": city,
        "start_date": start.isoformat(),
        "days": [
            day(
                index,
                start=start,
                attractions=[
                    attraction(names[(index * 2 + offset) % len(names)])
                    for offset in range(attractions_per_day)
                ],
                hotel_yuan=hotel_yuan,
                include_dinner=include_dinner,
            )
            for index in range(days)
        ],
        "overall_suggestions": ["早晚温差较大，带一件外套。"],
    }
