from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from travel_agent.observability.metrics import RunMetrics
from travel_agent.services.events import (
    ChannelEventSink,
    EventChannelRegistry,
    NodeEventSink,
)
from travel_agent.services.store import (
    MessageRecord,
    RunRecord,
    TripRecord,
    TripStore,
    utcnow,
)


GraphFactory = Callable[[NodeEventSink, RunMetrics], Any]


class TripRunner:
    """在后台线程执行图，并把真实节点进度推给 SSE 通道。"""

    def __init__(
        self,
        *,
        store: TripStore,
        graph_factory: GraphFactory,
        channels: EventChannelRegistry | None = None,
        max_workers: int = 2,
    ) -> None:
        self.store = store
        self.graph_factory = graph_factory
        self.channels = channels or EventChannelRegistry()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="trip-run",
        )

    def start(
        self,
        *,
        trip: TripRecord,
        run: RunRecord,
        state: dict[str, Any] | None,
        resume: bool = False,
    ) -> None:
        self.channels.create(run.id)
        try:
            self._executor.submit(self._execute, run, state, resume)
        except RuntimeError as exc:
            self._fail(run, exc, "EXECUTOR_CLOSED")

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _execute(
        self,
        run: RunRecord,
        state: dict[str, Any] | None,
        resume: bool,
    ) -> None:
        channel = self.channels.get(run.id)
        if channel is None:
            channel = self.channels.create(run.id)
        sink = ChannelEventSink(channel)
        metrics = RunMetrics()
        run.status = "running"
        run.started_at = run.started_at or utcnow()
        self.store.save_run(run)
        trip = self.store.get_trip(run.trip_id)
        previous_trip_status = trip.status if trip is not None else "queued"
        if trip is not None:
            trip.status = "running"
            self.store.save_trip(trip)

        try:
            graph = self.graph_factory(sink, metrics)
            config = {"configurable": {"thread_id": run.id}}
            payload = None if resume else state
            if getattr(graph, "checkpointer", None) is not None:
                result = graph.invoke(payload, config, durability="sync")
            else:
                result = graph.invoke(payload, config)
            if not isinstance(result, dict):
                raise RuntimeError("图没有返回可序列化状态")
            self._complete(
                run,
                result,
                metrics,
                sink,
                previous_trip_status=previous_trip_status,
            )
        except Exception as exc:  # noqa: BLE001 - 后台运行必须收敛所有失败
            self._fail(run, exc, type(exc).__name__)
        finally:
            channel.close()

    def _complete(
        self,
        run: RunRecord,
        state: dict[str, Any],
        metrics: RunMetrics,
        sink: ChannelEventSink,
        *,
        previous_trip_status: str,
    ) -> None:
        sink.flush_tokens("generate_itinerary")
        sink.flush_tokens("replan_days")
        trip = self.store.get_trip(run.trip_id)
        if trip is None:
            raise RuntimeError(f"行程 {run.trip_id} 不存在")

        outcome = _outcome(state)
        plan = state.get("plan") or trip.plan
        plan_version = int(state.get("plan_version") or trip.plan_version)
        changed_days = list(state.get("changed_days") or [])
        request = state.get("request") or trip.request

        if outcome in {"planned", "degraded"} and plan is not None:
            self.store.save_plan(
                trip.id,
                plan,
                status=outcome,
                changed_days=changed_days,
            )
            plan_version = int(plan.get("plan_version", plan_version))

        trip.status = _trip_status(outcome, previous_trip_status)
        trip.request = request
        trip.draft = state.get("draft") or trip.draft
        trip.plan = plan
        trip.plan_version = plan_version
        trip.tool_results = state.get("tool_results") or trip.tool_results
        trip.budget = state.get("budget") or trip.budget
        trip.warnings = list(state.get("warnings") or [])
        trip.issues = list(state.get("issues") or [])
        trip.missing_fields = list(state.get("missing_fields") or [])
        trip.clarification = state.get("clarification")
        trip.active_run_id = None
        trip.resumable_run_id = None
        if request and request.get("city") and trip.title == "新行程":
            trip.title = f"{request['city']} · {request.get('days', '')}天"
        self.store.save_trip(trip)

        message = _assistant_message(state, outcome, plan)
        if message is not None:
            content, kind = message
            self.store.add_message(
                trip.id,
                MessageRecord(role="assistant", kind=kind, content=content),
            )

        run.status = "failed" if outcome == "failed" else "completed"
        run.finished_at = utcnow()
        run.error = _first_error(state) if outcome == "failed" else None
        run.metrics = metrics.to_dict()
        run.state = _public_state(state)
        run.changed_days = changed_days
        self.store.save_run(run)

        channel = self.channels.get(run.id)
        if channel is not None:
            channel.publish(
                "done",
                {
                    **run.state,
                    "run_id": run.id,
                    "trip_id": trip.id,
                    "outcome": outcome,
                    "current_status": trip.status,
                    "assistant_message": _message_content(message),
                    "metrics": run.metrics,
                },
            )

    def _fail(self, run: RunRecord, exc: Exception, code: str) -> None:
        message = f"{type(exc).__name__}: {exc}"
        run.status = "failed"
        run.finished_at = utcnow()
        run.error = message
        run.error_code = code
        self.store.save_run(run)

        trip = self.store.get_trip(run.trip_id)
        if trip is not None:
            trip.status = "failed"
            trip.active_run_id = None
            self.store.save_trip(trip)
            self.store.add_message(
                trip.id,
                MessageRecord(
                    role="assistant",
                    kind="error",
                    content=f"运行失败：{message}",
                ),
            )

        channel = self.channels.get(run.id)
        if channel is not None:
            channel.publish(
                "error",
                {"run_id": run.id, "code": code, "message": message},
            )
            channel.publish(
                "done",
                {
                    "run_id": run.id,
                    "trip_id": run.trip_id,
                    "outcome": "failed",
                    "status": "failed",
                    "plan_status": "failed",
                    "run_status": "failed",
                    "errors": [message],
                    "changed_days": [],
                },
            )
            channel.close()


def _outcome(state: dict[str, Any]) -> str:
    request_status = state.get("status")
    plan_status = state.get("plan_status", "not_started")
    if request_status == "needs_clarification":
        return "needs_clarification"
    if plan_status in {"planned", "degraded"}:
        return plan_status
    if plan_status == "failed" or request_status == "failed":
        return "failed"
    intent = (state.get("intent") or {}).get("intent")
    if intent == "question":
        return "answered"
    if intent == "new_trip":
        return "new_trip_suggested"
    return "ready"


def _trip_status(outcome: str, previous: str) -> str:
    if outcome in {"planned", "degraded", "needs_clarification", "failed"}:
        return outcome
    if outcome in {"answered", "new_trip_suggested", "ready"}:
        return previous if previous in {"planned", "degraded"} else "ready"
    return "ready"


def _assistant_message(
    state: dict[str, Any],
    outcome: str,
    plan: dict[str, Any] | None,
) -> tuple[str, str] | None:
    explicit = state.get("assistant_message")
    if isinstance(explicit, str) and explicit.strip():
        kind = "answer" if outcome == "answered" else "text"
        return explicit.strip(), kind
    if outcome == "needs_clarification":
        clarification = state.get("clarification")
        if isinstance(clarification, str) and clarification.strip():
            return clarification.strip(), "clarification"
        return "还需要补充一些信息才能继续。", "clarification"
    if outcome in {"planned", "degraded"} and plan is not None:
        days = len(plan.get("days") or [])
        budget = plan.get("budget") or {}
        return (
            f"已生成 {days} 天行程，预计花费 {budget.get('total_yuan', '?')} 元，"
            f"预算 {budget.get('budget_limit_yuan', '?')} 元。",
            "plan",
        )
    if outcome == "failed":
        error = _first_error(state) or "未知错误"
        if plan is not None:
            return f"这次修改没有成功，已保留上一版行程。原因：{error}", "error"
        return f"这次没有生成行程。原因：{error}", "error"
    return None


def _message_content(message: tuple[str, str] | None) -> str | None:
    return message[0] if message is not None else None


def _first_error(state: dict[str, Any]) -> str | None:
    errors = state.get("errors") or []
    return str(errors[-1]) if errors else None


def _public_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": state.get("status"),
        "plan_status": state.get("plan_status", "not_started"),
        "request": state.get("request"),
        "plan": state.get("plan"),
        "plan_version": state.get("plan_version", 0),
        "warnings": list(state.get("warnings") or []),
        "issues": list(state.get("issues") or []),
        "clarification": state.get("clarification"),
        "missing_fields": list(state.get("missing_fields") or []),
        "errors": list(state.get("errors") or []),
        "trace": list(state.get("trace") or []),
        "changed_days": list(state.get("changed_days") or []),
        "assistant_message": state.get("assistant_message"),
        "intent": state.get("intent"),
        "scope": state.get("scope"),
    }
