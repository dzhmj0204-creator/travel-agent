from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Turn:
    """一轮用户输入及本轮模型应返回的脚本化结果。"""

    text: str
    responses: Mapping[str, tuple[Any, ...]] = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True)
class CheckResult:
    """一条评估断言，失败时保留预期与实际的差异。"""

    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True)
class TurnObservation:
    """一轮执行后的可检查快照。"""

    index: int
    text: str
    outcome: str
    trip_status: str
    request: dict[str, Any] | None
    plan: dict[str, Any] | None
    plan_version: int
    changed_days: list[int]
    trace: list[str]
    errors: list[str]
    warnings: list[str]
    missing_fields: list[str]
    assistant_message: str | None
    messages: list[dict[str, Any]]
    snapshot: dict[str, Any]


@dataclass(frozen=True)
class ScenarioObservation:
    """一个场景所有轮次、模型调用与耗时的汇总。"""

    turns: tuple[TurnObservation, ...]
    calls_by_kind: Mapping[str, int]
    calls: tuple[Mapping[str, Any], ...]
    pending_responses: Mapping[str, int]
    duration_ms: int

    @property
    def final(self) -> TurnObservation:
        if not self.turns:
            raise ValueError("场景没有任何轮次")
        return self.turns[-1]


@dataclass(frozen=True)
class Scenario:
    """固定输入、固定模型输出的可重复评估场景。"""

    scenario_id: str
    category: str
    description: str
    turns: tuple[Turn, ...]
    verify: Callable[[ScenarioObservation], list[CheckResult]]
    providers: str = "default"


@dataclass(frozen=True)
class ScenarioResult:
    scenario_id: str
    category: str
    description: str
    passed: bool
    outcome: str
    checks: tuple[CheckResult, ...]
    duration_ms: int
    turn_outcomes: tuple[str, ...]
    llm_calls: Mapping[str, int]
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "category": self.category,
            "description": self.description,
            "passed": self.passed,
            "outcome": self.outcome,
            "duration_ms": self.duration_ms,
            "turn_outcomes": list(self.turn_outcomes),
            "llm_calls": dict(self.llm_calls),
            "error": self.error,
            "checks": [
                {
                    "name": check.name,
                    "passed": check.passed,
                    "detail": check.detail,
                }
                for check in self.checks
            ],
        }


@dataclass(frozen=True)
class EvaluationSummary:
    results: tuple[ScenarioResult, ...]
    started_at: datetime
    duration_ms: int

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for result in self.results if result.passed)

    @property
    def failed(self) -> int:
        return self.total - self.passed

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0

    def by_category(self) -> dict[str, dict[str, int]]:
        summary: dict[str, dict[str, int]] = {}
        for result in self.results:
            bucket = summary.setdefault(
                result.category,
                {"total": 0, "passed": 0, "failed": 0},
            )
            bucket["total"] += 1
            if result.passed:
                bucket["passed"] += 1
            else:
                bucket["failed"] += 1
        return summary

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(),
            "duration_ms": self.duration_ms,
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "pass_rate": round(self.pass_rate, 4),
            "by_category": self.by_category(),
            "results": [result.to_dict() for result in self.results],
        }
