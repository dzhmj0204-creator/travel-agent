from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def new_id() -> str:
    return uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class MessageRecord(BaseModel):
    """一条用户或助手消息。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=new_id)
    seq: int = Field(default=0, ge=0)
    role: str
    kind: str = "text"
    content: str
    created_at: datetime = Field(default_factory=utcnow)


class PlanRecord(BaseModel):
    """一次行程版本快照。"""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    status: str
    payload: dict[str, Any]
    changed_days: list[int] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


class RunRecord(BaseModel):
    """一次图执行的持久化记录。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=new_id)
    trip_id: str
    status: str = "queued"
    mode: str = "initial"
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    error: str | None = None
    error_code: str | None = None
    metrics: dict[str, Any] | None = None
    state: dict[str, Any] | None = None
    checkpoint_thread_id: str | None = None
    changed_days: list[int] = Field(default_factory=list)


class TripRecord(BaseModel):
    """一个行程会话的业务快照。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=new_id)
    user_id: str = "local"
    title: str = "新行程"
    status: str = "queued"
    request: dict[str, Any] | None = None
    draft: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    plan_version: int = 0
    tool_results: dict[str, dict[str, Any]] = Field(default_factory=dict)
    budget: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    issues: list[dict[str, Any]] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    clarification: str | None = None
    active_run_id: str | None = None
    resumable_run_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class TripStore(Protocol):
    def create_trip(self, trip: TripRecord) -> TripRecord: ...

    def get_trip(self, trip_id: str) -> TripRecord | None: ...

    def list_trips(self, *, limit: int = 20) -> list[TripRecord]: ...

    def save_trip(self, trip: TripRecord) -> TripRecord: ...

    def add_message(self, trip_id: str, message: MessageRecord) -> MessageRecord: ...

    def list_messages(self, trip_id: str) -> list[MessageRecord]: ...

    def save_plan(
        self,
        trip_id: str,
        plan: dict[str, Any],
        *,
        status: str,
        changed_days: list[int],
    ) -> PlanRecord: ...

    def list_plans(self, trip_id: str) -> list[PlanRecord]: ...

    def create_run(self, run: RunRecord) -> RunRecord: ...

    def save_run(self, run: RunRecord) -> RunRecord: ...

    def get_run(self, run_id: str) -> RunRecord | None: ...

    def get_latest_run(self, trip_id: str) -> RunRecord | None: ...

    def mark_stale_runs_interrupted(self) -> list[RunRecord]: ...

    def ping(self) -> None: ...

    def close(self) -> None: ...


class InMemoryTripStore:
    """阶段 A 使用的进程内存储，接口与 MySQL 仓储保持一致。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._trips: dict[str, TripRecord] = {}
        self._messages: dict[str, list[MessageRecord]] = {}
        self._plans: dict[str, list[PlanRecord]] = {}
        self._runs: dict[str, RunRecord] = {}

    def create_trip(self, trip: TripRecord) -> TripRecord:
        with self._lock:
            stored = trip.model_copy(deep=True)
            self._trips[stored.id] = stored
            self._messages.setdefault(stored.id, [])
            self._plans.setdefault(stored.id, [])
            return stored.model_copy(deep=True)

    def get_trip(self, trip_id: str) -> TripRecord | None:
        with self._lock:
            trip = self._trips.get(trip_id)
            return trip.model_copy(deep=True) if trip is not None else None

    def list_trips(self, *, limit: int = 20) -> list[TripRecord]:
        with self._lock:
            trips = sorted(
                self._trips.values(),
                key=lambda item: item.updated_at,
                reverse=True,
            )
            return [item.model_copy(deep=True) for item in trips[:limit]]

    def save_trip(self, trip: TripRecord) -> TripRecord:
        with self._lock:
            updated = trip.model_copy(deep=True)
            updated.updated_at = utcnow()
            self._trips[updated.id] = updated
            self._messages.setdefault(updated.id, [])
            self._plans.setdefault(updated.id, [])
            return updated.model_copy(deep=True)

    def add_message(self, trip_id: str, message: MessageRecord) -> MessageRecord:
        with self._lock:
            messages = self._messages.setdefault(trip_id, [])
            stored = message.model_copy(deep=True)
            stored.seq = len(messages) + 1
            messages.append(stored)
            trip = self._trips.get(trip_id)
            if trip is not None:
                trip.updated_at = utcnow()
            return stored.model_copy(deep=True)

    def list_messages(self, trip_id: str) -> list[MessageRecord]:
        with self._lock:
            return [
                item.model_copy(deep=True)
                for item in self._messages.get(trip_id, [])
            ]

    def save_plan(
        self,
        trip_id: str,
        plan: dict[str, Any],
        *,
        status: str,
        changed_days: list[int],
    ) -> PlanRecord:
        with self._lock:
            version = int(plan.get("plan_version", 1))
            record = PlanRecord(
                version=version,
                status=status,
                payload=plan,
                changed_days=list(changed_days),
            )
            plans = self._plans.setdefault(trip_id, [])
            for index, existing in enumerate(plans):
                if existing.version == version:
                    plans[index] = record
                    return record.model_copy(deep=True)
            plans.append(record)
            plans.sort(key=lambda item: item.version)
            trip = self._trips.get(trip_id)
            if trip is not None:
                trip.plan = plan
                trip.plan_version = version
                trip.updated_at = utcnow()
            return record.model_copy(deep=True)

    def list_plans(self, trip_id: str) -> list[PlanRecord]:
        with self._lock:
            return [
                item.model_copy(deep=True)
                for item in self._plans.get(trip_id, [])
            ]

    def create_run(self, run: RunRecord) -> RunRecord:
        with self._lock:
            stored = run.model_copy(deep=True)
            self._runs[stored.id] = stored
            return stored.model_copy(deep=True)

    def save_run(self, run: RunRecord) -> RunRecord:
        with self._lock:
            stored = run.model_copy(deep=True)
            self._runs[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            run = self._runs.get(run_id)
            return run.model_copy(deep=True) if run is not None else None

    def get_latest_run(self, trip_id: str) -> RunRecord | None:
        with self._lock:
            runs = [run for run in self._runs.values() if run.trip_id == trip_id]
            if not runs:
                return None
            latest = max(runs, key=lambda item: item.started_at)
            return latest.model_copy(deep=True)

    def mark_stale_runs_interrupted(self) -> list[RunRecord]:
        with self._lock:
            changed: list[RunRecord] = []
            for run in self._runs.values():
                if run.status in {"queued", "running"}:
                    run.status = "interrupted"
                    run.finished_at = utcnow()
                    run.error = "进程重启，运行被中断"
                    changed.append(run.model_copy(deep=True))
            return changed

    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None
