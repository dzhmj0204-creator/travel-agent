from __future__ import annotations

import time
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from travel_agent.evaluation.fixtures import (
    ScriptedLLM,
    build_factory,
    build_providers,
)
from travel_agent.evaluation.types import (
    CheckResult,
    EvaluationSummary,
    Scenario,
    ScenarioObservation,
    ScenarioResult,
    TurnObservation,
)
from travel_agent.services.runner import TripRunner
from travel_agent.services.store import InMemoryTripStore
from travel_agent.services.trip_service import TripService


class EvaluationError(RuntimeError):
    """场景执行失败，而不是业务结果失败。"""


def run_all(scenarios: Iterable[Scenario] | None = None) -> EvaluationSummary:
    if scenarios is None:
        from travel_agent.evaluation.scenarios import SCENARIOS

        scenarios = SCENARIOS
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    results = tuple(run_scenario(scenario) for scenario in scenarios)
    return EvaluationSummary(
        results=results,
        started_at=started_at,
        duration_ms=int((time.perf_counter() - started) * 1000),
    )


def run_scenario(scenario: Scenario) -> ScenarioResult:
    started = time.perf_counter()
    llm = ScriptedLLM()
    providers = build_providers(scenario.providers)
    store = InMemoryTripStore()
    runner = TripRunner(
        store=store,
        graph_factory=build_factory(llm, providers),
        max_workers=1,
    )
    service = TripService(store=store, runner=runner, max_message_length=2000)
    observations: list[TurnObservation] = []
    checks: list[CheckResult] = []
    error: str | None = None
    trip_id: str | None = None
    try:
        for index, turn in enumerate(scenario.turns):
            pending = llm.pending()
            if pending:
                raise EvaluationError(f"上一轮仍有未消费响应：{pending}")
            llm.load(dict(turn.responses))
            if index == 0:
                trip, run = service.create_trip(turn.text)
                trip_id = trip.id
            else:
                if trip_id is None:
                    raise EvaluationError("缺少 trip_id，无法继续会话")
                trip, run = service.send_message(trip_id, turn.text)
            snapshot = _wait_for_run(store, service, run.id)
            observations.append(_observe(index, turn.text, snapshot))
            pending_after = llm.pending()
            if pending_after:
                raise EvaluationError(f"本轮响应未被消费：{pending_after}")
        observation = ScenarioObservation(
            turns=tuple(observations),
            calls_by_kind=dict(llm.calls_by_kind),
            calls=tuple(llm.calls),
            pending_responses=llm.pending(),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        checks = list(scenario.verify(observation))
        outcome = observation.final.outcome
    except Exception as exc:  # noqa: BLE001 - 评估必须把执行异常转成明确失败
        error = f"{type(exc).__name__}: {exc}"
        checks.append(
            CheckResult(
                name="场景执行成功",
                passed=False,
                detail=error,
            )
        )
        outcome = "error"
    finally:
        runner.close()

    passed = bool(checks) and all(item.passed for item in checks)
    return ScenarioResult(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        description=scenario.description,
        passed=passed,
        outcome=outcome,
        checks=tuple(checks),
        duration_ms=int((time.perf_counter() - started) * 1000),
        turn_outcomes=tuple(item.outcome for item in observations),
        llm_calls=dict(llm.calls_by_kind),
        error=error,
    )


def _wait_for_run(
    store: InMemoryTripStore,
    service: TripService,
    run_id: str,
    *,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        run = store.get_run(run_id)
        if run is not None and run.status not in {"queued", "running"}:
            trip = store.get_trip(run.trip_id)
            if trip is None:
                raise EvaluationError(f"运行 {run_id} 对应的行程不存在")
            return service.snapshot(trip.id)
        time.sleep(0.005)
    raise TimeoutError(f"运行 {run_id} 在 {timeout_seconds}s 内未结束")


def _observe(index: int, text: str, snapshot: dict[str, Any]) -> TurnObservation:
    last_run = snapshot.get("last_run") or {}
    state = last_run.get("state") or {}
    outcome = _outcome(last_run)
    messages = snapshot.get("messages") or []
    assistant_messages = [
        message for message in messages if message.get("role") == "assistant"
    ]
    assistant_message = state.get("assistant_message")
    if not assistant_message and assistant_messages:
        assistant_message = assistant_messages[-1].get("content")
    errors = list(state.get("errors") or [])
    if last_run.get("error") and last_run["error"] not in errors:
        errors.append(last_run["error"])
    return TurnObservation(
        index=index,
        text=text,
        outcome=outcome,
        trip_status=str(snapshot.get("status")),
        request=snapshot.get("request"),
        plan=snapshot.get("plan"),
        plan_version=int(snapshot.get("plan_version") or 0),
        changed_days=list(
            last_run.get("changed_days") or state.get("changed_days") or []
        ),
        trace=list(state.get("trace") or []),
        errors=errors,
        warnings=list(snapshot.get("warnings") or []),
        missing_fields=list(snapshot.get("missing_fields") or []),
        assistant_message=assistant_message,
        messages=list(messages),
        snapshot=snapshot,
    )


def _outcome(last_run: dict[str, Any]) -> str:
    if last_run.get("status") == "failed" and not last_run.get("state"):
        return "failed"
    state = last_run.get("state") or {}
    request_status = state.get("status")
    plan_status = state.get("plan_status", "not_started")
    if request_status == "needs_clarification":
        return "needs_clarification"
    if plan_status in {"planned", "degraded"}:
        return str(plan_status)
    if plan_status == "failed" or request_status == "failed":
        return "failed"
    intent = (state.get("intent") or {}).get("intent")
    if intent == "question":
        return "answered"
    if intent == "new_trip":
        return "new_trip_suggested"
    return "ready"
