from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from travel_agent.domain.common import GeoPoint


class Attraction(BaseModel):
    """单个景点/活动。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    address: str | None = None
    location: GeoPoint | None = None
    category: str | None = None
    visit_minutes: int = Field(default=90, gt=0, le=600)
    ticket_yuan: int = Field(default=0, ge=0)
    notes: str | None = None


class Meal(BaseModel):
    """一餐安排。"""

    model_config = ConfigDict(extra="forbid")

    slot: Literal["breakfast", "lunch", "dinner", "snack"]
    name: str = Field(min_length=1)
    estimated_yuan: int = Field(default=0, ge=0)
    notes: str | None = None


class Hotel(BaseModel):
    """当晚住宿。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    estimated_yuan_per_night: int = Field(default=0, ge=0)


class TransportLeg(BaseModel):
    """一段点对点交通。"""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["walk", "transit", "drive", "other"]
    from_name: str = Field(min_length=1)
    to_name: str = Field(min_length=1)
    minutes: int = Field(default=0, ge=0, le=300)
    estimated_yuan: int = Field(default=0, ge=0)


class DayPlan(BaseModel):
    """单日行程。景点为空是合法的，密度规则交给 validators 判断。"""

    model_config = ConfigDict(extra="forbid")

    date: date
    day_index: int = Field(ge=0)
    summary: str = ""
    attractions: list[Attraction] = Field(default_factory=list)
    meals: list[Meal] = Field(default_factory=list)
    hotel: Hotel | None = None
    transport: list[TransportLeg] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ItineraryDraft(BaseModel):
    """模型唯一被允许生成的层：只有行程骨架，不含任何金额汇总。"""

    model_config = ConfigDict(extra="forbid")

    city: str = Field(min_length=1)
    start_date: date
    days: list[DayPlan] = Field(min_length=1)
    overall_suggestions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_day_sequence(self) -> "ItineraryDraft":
        for expected_index, day in enumerate(self.days):
            if day.day_index != expected_index:
                raise ValueError(
                    f"day_index 必须从 0 连续递增，第 {expected_index} 项为 {day.day_index}"
                )
            expected_date = self.start_date + timedelta(days=expected_index)
            if day.date != expected_date:
                raise ValueError(
                    f"第 {expected_index} 天日期应为 {expected_date}，实际为 {day.date}"
                )
        return self


class BudgetBreakdown(BaseModel):
    """预算必须由代码计算，并在模型层校验算术自洽。"""

    model_config = ConfigDict(extra="forbid")

    attractions_yuan: int = Field(ge=0)
    meals_yuan: int = Field(ge=0)
    hotels_yuan: int = Field(ge=0)
    transport_yuan: int = Field(ge=0)
    total_yuan: int = Field(ge=0)
    budget_limit_yuan: int = Field(gt=0)
    within_budget: bool
    over_by_yuan: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_arithmetic(self) -> "BudgetBreakdown":
        expected_total = (
            self.attractions_yuan
            + self.meals_yuan
            + self.hotels_yuan
            + self.transport_yuan
        )
        if self.total_yuan != expected_total:
            raise ValueError(
                f"total_yuan 应为 {expected_total}，实际为 {self.total_yuan}"
            )

        expected_over = max(0, self.total_yuan - self.budget_limit_yuan)
        if self.over_by_yuan != expected_over:
            raise ValueError(
                f"over_by_yuan 应为 {expected_over}，实际为 {self.over_by_yuan}"
            )

        if self.within_budget != (self.total_yuan <= self.budget_limit_yuan):
            raise ValueError("within_budget 与 total_yuan / budget_limit_yuan 不一致")
        return self


class TripPlan(ItineraryDraft):
    """可保存、可展示、可版本化的成品行程。"""

    plan_id: str = Field(min_length=1)
    plan_version: int = Field(default=1, ge=1)
    budget: BudgetBreakdown
