from __future__ import annotations

from typing import Any

from travel_agent.graph.state import create_initial_state
from travel_agent.services.runner import TripRunner
from travel_agent.services.store import (
    MessageRecord,
    RunRecord,
    TripRecord,
    TripStore,
    new_id,
    utcnow,
)


class TripNotFoundError(LookupError):
    """行程不存在。"""


class RunConflictError(RuntimeError):
    """同一行程已有运行中的任务，或没有可恢复任务。"""


class TripService:
    """把存储、状态装载和后台运行器编排成 API 可用的用例。"""

    def __init__(
        self,
        *,
        store: TripStore,
        runner: TripRunner,
        max_message_length: int = 2000,
    ) -> None:
        self.store = store
        self.runner = runner
        self.max_message_length = max_message_length

    def create_trip(self, text: str, *, user_id: str = "local") -> tuple[TripRecord, RunRecord]:
        content = self._clean_text(text)
        trip = self.store.create_trip(
            TripRecord(user_id=user_id, status="queued")
        )
        self.store.add_message(
            trip.id,
            MessageRecord(role="user", kind="request", content=content),
        )
        run = RunRecord(
            trip_id=trip.id,
            status="queued",
            mode="initial",
            checkpoint_thread_id=None,
        )
        run.checkpoint_thread_id = run.id
        self.store.create_run(run)
        trip.active_run_id = run.id
        self.store.save_trip(trip)

        state = create_initial_state(content)
        state["run_id"] = run.id
        state["mode"] = "initial"
        state["messages"] = self._message_dicts(trip.id)
        self.store.save_run(run.model_copy(update={"state": state}))
        self.runner.start(trip=trip, run=run, state=state)
        return trip, run

    def send_message(self, trip_id: str, text: str) -> tuple[TripRecord, RunRecord]:
        trip = self.require_trip(trip_id)
        self._ensure_idle(trip)
        content = self._clean_text(text)
        self.store.add_message(
            trip.id,
            MessageRecord(role="user", kind="message", content=content),
        )

        mode = self._mode_for(trip)
        state = create_initial_state(content)
        state["run_id"] = None
        state["mode"] = mode
        state["messages"] = self._message_dicts(trip.id)
        self._seed_state(state, trip, mode)

        run = RunRecord(
            trip_id=trip.id,
            status="queued",
            mode=mode,
            checkpoint_thread_id=None,
        )
        run.checkpoint_thread_id = run.id
        state["run_id"] = run.id
        run.state = state
        self.store.create_run(run)

        trip.active_run_id = run.id
        trip.resumable_run_id = None
        self.store.save_trip(trip)
        self.runner.start(trip=trip, run=run, state=state)
        return trip, run

    def resume(self, trip_id: str) -> tuple[TripRecord, RunRecord]:
        trip = self.require_trip(trip_id)
        self._ensure_idle(trip)
        latest = self.store.get_latest_run(trip.id)
        if latest is None or latest.status not in {"interrupted", "failed"}:
            raise RunConflictError("没有可恢复的运行")
        latest.status = "queued"
        latest.started_at = utcnow()
        latest.finished_at = None
        latest.error = None
        latest.error_code = None
        self.store.save_run(latest)
        trip.active_run_id = latest.id
        trip.resumable_run_id = None
        self.store.save_trip(trip)
        self.runner.start(trip=trip, run=latest, state=None, resume=True)
        return trip, latest

    def snapshot(self, trip_id: str) -> dict[str, Any]:
        trip = self.require_trip(trip_id)
        messages = self.store.list_messages(trip.id)
        plans = self.store.list_plans(trip.id)
        latest = self.store.get_latest_run(trip.id)
        active = self._active_run(trip)
        resumable_id = trip.resumable_run_id
        if resumable_id is None and latest is not None:
            if latest.status == "interrupted":
                resumable_id = latest.id
        return {
            "trip_id": trip.id,
            "user_id": trip.user_id,
            "title": trip.title,
            "status": trip.status,
            "request": trip.request,
            "plan": trip.plan,
            "plan_version": trip.plan_version,
            "warnings": trip.warnings,
            "issues": trip.issues,
            "missing_fields": trip.missing_fields,
            "clarification": trip.clarification,
            "tool_results": trip.tool_results,
            "budget": trip.budget,
            "messages": [item.model_dump(mode="json") for item in messages],
            "plans": [
                {
                    "version": item.version,
                    "status": item.status,
                    "changed_days": item.changed_days,
                    "created_at": item.created_at,
                }
                for item in plans
            ],
            "active_run_id": active.id if active is not None else None,
            "resumable_run_id": resumable_id,
            "resumable": resumable_id is not None,
            "last_run": latest.model_dump(mode="json") if latest is not None else None,
            "created_at": trip.created_at,
            "updated_at": trip.updated_at,
        }

    def list_trips(self, *, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 50))
        result: list[dict[str, Any]] = []
        for trip in self.store.list_trips(limit=limit):
            result.append(
                {
                    "trip_id": trip.id,
                    "title": trip.title,
                    "status": trip.status,
                    "plan_version": trip.plan_version,
                    "request": trip.request,
                    "updated_at": trip.updated_at,
                }
            )
        return result

    def list_plans(self, trip_id: str) -> list[dict[str, Any]]:
        self.require_trip(trip_id)
        return [
            {
                "version": item.version,
                "status": item.status,
                "changed_days": item.changed_days,
                "created_at": item.created_at,
            }
            for item in self.store.list_plans(trip_id)
        ]

    def health(self) -> dict[str, Any]:
        try:
            self.store.ping()
            database = "ok"
        except Exception as exc:  # noqa: BLE001 - 健康检查必须返回可读状态
            database = f"error: {exc}"
        return {"status": "ok" if database == "ok" else "degraded", "database": database}

    def mark_stale_on_startup(self) -> None:
        for run in self.store.mark_stale_runs_interrupted():
            trip = self.store.get_trip(run.trip_id)
            if trip is None:
                continue
            if trip.active_run_id == run.id:
                trip.active_run_id = None
                trip.status = "interrupted"
            trip.resumable_run_id = run.id
            self.store.save_trip(trip)

    def require_trip(self, trip_id: str) -> TripRecord:
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(trip_id)
        return trip

    def _clean_text(self, text: str) -> str:
        content = text.strip()
        if not content:
            raise ValueError("消息不能为空")
        if len(content) > self.max_message_length:
            raise ValueError(f"消息长度不能超过 {self.max_message_length} 字")
        return content

    def _mode_for(self, trip: TripRecord) -> str:
        if trip.plan is not None and trip.plan_version > 0:
            return "followup"
        if trip.draft is not None and trip.status == "needs_clarification":
            return "clarify"
        return "initial"

    def _seed_state(
        self,
        state: dict[str, Any],
        trip: TripRecord,
        mode: str,
    ) -> None:
        if mode == "clarify":
            state["draft"] = trip.draft
            state["status"] = "needs_clarification"
            state["missing_fields"] = []
        if mode == "followup":
            state["request"] = trip.request
            state["status"] = "ready"
            state["previous_plan"] = trip.plan
            state["plan"] = None
            state["plan_version"] = trip.plan_version
            state["tool_results"] = trip.tool_results
            state["budget"] = trip.budget
            state["warnings"] = list(trip.warnings)
            state["issues"] = list(trip.issues)

    def _message_dicts(self, trip_id: str) -> list[dict[str, Any]]:
        return [
            item.model_dump(mode="json")
            for item in self.store.list_messages(trip_id)
        ]

    def _ensure_idle(self, trip: TripRecord) -> None:
        active = self._active_run(trip)
        if active is not None:
            raise RunConflictError("当前行程仍在生成中")

    def _active_run(self, trip: TripRecord) -> RunRecord | None:
        if not trip.active_run_id:
            return None
        run = self.store.get_run(trip.active_run_id)
        if run is None:
            trip.active_run_id = None
            self.store.save_trip(trip)
            return None
        if run.status not in {"queued", "running"}:
            trip.active_run_id = None
            self.store.save_trip(trip)
            return None
        return run
