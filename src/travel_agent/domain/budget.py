from __future__ import annotations

from travel_agent.domain.plan import BudgetBreakdown, ItineraryDraft


def compute_budget(draft: ItineraryDraft, budget_limit_yuan: int) -> BudgetBreakdown:
    """按行程骨架逐项汇总预算，并判定是否超支。

    金额只从行程数据中累加，不读取外部状态，保证纯函数语义：
    同样的 draft 与 budget_limit_yuan 必然得到同样的 BudgetBreakdown。
    """
    if budget_limit_yuan <= 0:
        raise ValueError("预算上限必须大于 0")

    attractions_yuan = sum(
        attraction.ticket_yuan
        for day in draft.days
        for attraction in day.attractions
    )
    meals_yuan = sum(meal.estimated_yuan for day in draft.days for meal in day.meals)
    hotels_yuan = sum(
        day.hotel.estimated_yuan_per_night
        for day in draft.days
        if day.hotel is not None
    )
    transport_yuan = sum(
        leg.estimated_yuan for day in draft.days for leg in day.transport
    )
    total_yuan = attractions_yuan + meals_yuan + hotels_yuan + transport_yuan

    return BudgetBreakdown(
        attractions_yuan=attractions_yuan,
        meals_yuan=meals_yuan,
        hotels_yuan=hotels_yuan,
        transport_yuan=transport_yuan,
        total_yuan=total_yuan,
        budget_limit_yuan=budget_limit_yuan,
        within_budget=total_yuan <= budget_limit_yuan,
        over_by_yuan=max(0, total_yuan - budget_limit_yuan),
    )
