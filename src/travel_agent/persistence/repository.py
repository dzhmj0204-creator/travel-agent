from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from travel_agent.persistence.models import (
    Base,
    MessageRow,
    PlanRow,
    RunRow,
    TripRow,
    UserRow,
)
from travel_agent.services.store import (
    MessageRecord,
    PlanRecord,
    RunRecord,
    TripRecord,
    utcnow,
)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def build_engine(database_url: str) -> Engine:
    kwargs: dict[str, Any] = {"pool_pre_ping": True, "future": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_recycle"] = 1800
    return create_engine(database_url, **kwargs)


class SqlTripStore:
    """基于 SQLAlchemy 的行程仓储，MySQL 与 SQLite 共用同一契约。"""

    def __init__(
        self,
        database_url: str,
        *,
        create_schema: bool = False,
    ) -> None:
        self.engine = build_engine(database_url)
        self._sessions = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            future=True,
        )
        if create_schema:
            Base.metadata.create_all(self.engine)

    def create_schema(self) -> None:
        Base.metadata.create_all(self.engine)

    def create_trip(self, trip: TripRecord) -> TripRecord:
        with self._sessions.begin() as session:
            if session.get(UserRow, trip.user_id) is None:
                session.add(
                    UserRow(
                        id=trip.user_id,
                        display_name="本地用户",
                        created_at=utcnow(),
                    )
                )
                session.flush()
            session.add(_trip_row(trip))
        return trip.model_copy(deep=True)

    def get_trip(self, trip_id: str) -> TripRecord | None:
        with self._sessions() as session:
            row = session.get(TripRow, trip_id)
            return _trip_record(row) if row is not None else None

    def list_trips(self, *, limit: int = 20) -> list[TripRecord]:
        with self._sessions() as session:
            rows = session.scalars(
                select(TripRow)
                .order_by(TripRow.updated_at.desc(), TripRow.id.desc())
                .limit(limit)
            ).all()
            return [_trip_record(row) for row in rows]

    def save_trip(self, trip: TripRecord) -> TripRecord:
        updated_at = utcnow()
        with self._sessions.begin() as session:
            row = session.get(TripRow, trip.id)
            if row is None:
                raise KeyError(trip.id)
            _apply_trip(row, trip)
            row.updated_at = updated_at
        return trip.model_copy(update={"updated_at": updated_at}, deep=True)

    def add_message(self, trip_id: str, message: MessageRecord) -> MessageRecord:
        with self._sessions.begin() as session:
            trip = session.get(TripRow, trip_id, with_for_update=True)
            if trip is None:
                raise KeyError(trip_id)
            current = session.scalar(
                select(func.max(MessageRow.seq)).where(MessageRow.trip_id == trip_id)
            )
            stored = message.model_copy(deep=True)
            stored.seq = int(current or 0) + 1
            session.add(
                MessageRow(
                    id=stored.id,
                    trip_id=trip_id,
                    seq=stored.seq,
                    role=stored.role,
                    kind=stored.kind,
                    content=stored.content,
                    created_at=stored.created_at,
                )
            )
            trip.updated_at = utcnow()
        return stored

    def list_messages(self, trip_id: str) -> list[MessageRecord]:
        with self._sessions() as session:
            rows = session.scalars(
                select(MessageRow)
                .where(MessageRow.trip_id == trip_id)
                .order_by(MessageRow.seq)
            ).all()
            return [
                MessageRecord(
                    id=row.id,
                    seq=row.seq,
                    role=row.role,
                    kind=row.kind,
                    content=row.content,
                    created_at=_aware(row.created_at),
                )
                for row in rows
            ]

    def save_plan(
        self,
        trip_id: str,
        plan: dict[str, Any],
        *,
        status: str,
        changed_days: list[int],
    ) -> PlanRecord:
        version = int(plan.get("plan_version", 1))
        created_at = utcnow()
        values = {
            "trip_id": trip_id,
            "version": version,
            "status": status,
            "payload": plan,
            "changed_days": list(changed_days),
            "created_at": created_at,
        }
        with self._sessions.begin() as session:
            trip = session.get(TripRow, trip_id, with_for_update=True)
            if trip is None:
                raise KeyError(trip_id)
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect == "mysql":
                statement = mysql_insert(PlanRow).values(**values)
                statement = statement.on_duplicate_key_update(
                    status=statement.inserted.status,
                    payload=statement.inserted.payload,
                    changed_days=statement.inserted.changed_days,
                    created_at=statement.inserted.created_at,
                )
                session.execute(statement)
            elif dialect == "sqlite":
                statement = sqlite_insert(PlanRow).values(**values)
                statement = statement.on_conflict_do_update(
                    index_elements=[PlanRow.trip_id, PlanRow.version],
                    set_={
                        "status": statement.excluded.status,
                        "payload": statement.excluded.payload,
                        "changed_days": statement.excluded.changed_days,
                        "created_at": statement.excluded.created_at,
                    },
                )
                session.execute(statement)
            else:
                existing = session.get(PlanRow, (trip_id, version))
                if existing is None:
                    session.add(PlanRow(**values))
                else:
                    existing.status = status
                    existing.payload = plan
                    existing.changed_days = list(changed_days)
                    existing.created_at = created_at
            trip.plan = plan
            trip.plan_version = version
            trip.updated_at = created_at
        return PlanRecord(
            version=version,
            status=status,
            payload=plan,
            changed_days=list(changed_days),
            created_at=created_at,
        )

    def list_plans(self, trip_id: str) -> list[PlanRecord]:
        with self._sessions() as session:
            rows = session.scalars(
                select(PlanRow)
                .where(PlanRow.trip_id == trip_id)
                .order_by(PlanRow.version)
            ).all()
            return [
                PlanRecord(
                    version=row.version,
                    status=row.status,
                    payload=row.payload,
                    changed_days=list(row.changed_days or []),
                    created_at=_aware(row.created_at),
                )
                for row in rows
            ]

    def create_run(self, run: RunRecord) -> RunRecord:
        with self._sessions.begin() as session:
            session.add(_run_row(run))
        return run.model_copy(deep=True)

    def save_run(self, run: RunRecord) -> RunRecord:
        with self._sessions.begin() as session:
            row = session.get(RunRow, run.id)
            if row is None:
                session.add(_run_row(run))
            else:
                _apply_run(row, run)
        return run.model_copy(deep=True)

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._sessions() as session:
            row = session.get(RunRow, run_id)
            return _run_record(row) if row is not None else None

    def get_latest_run(self, trip_id: str) -> RunRecord | None:
        with self._sessions() as session:
            row = session.scalar(
                select(RunRow)
                .where(RunRow.trip_id == trip_id)
                .order_by(RunRow.started_at.desc())
                .limit(1)
            )
            return _run_record(row) if row is not None else None

    def mark_stale_runs_interrupted(self) -> list[RunRecord]:
        changed: list[RunRecord] = []
        with self._sessions.begin() as session:
            rows = session.scalars(
                select(RunRow).where(RunRow.status.in_(["queued", "running"]))
            ).all()
            for row in rows:
                row.status = "interrupted"
                row.finished_at = utcnow()
                row.error = "进程重启，运行被中断"
                changed.append(_run_record(row))
        return changed

    def delete_trip(self, trip_id: str) -> None:
        """仅供冒烟与测试清理；业务层不暴露删除接口。"""

        with self._sessions.begin() as session:
            session.execute(delete(MessageRow).where(MessageRow.trip_id == trip_id))
            session.execute(delete(PlanRow).where(PlanRow.trip_id == trip_id))
            session.execute(delete(RunRow).where(RunRow.trip_id == trip_id))
            session.execute(delete(TripRow).where(TripRow.id == trip_id))

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def close(self) -> None:
        self.engine.dispose()


def _trip_row(trip: TripRecord) -> TripRow:
    return TripRow(
        id=trip.id,
        user_id=trip.user_id,
        title=trip.title,
        status=trip.status,
        request=trip.request,
        draft=trip.draft,
        plan=trip.plan,
        plan_version=trip.plan_version,
        tool_results=trip.tool_results,
        budget=trip.budget,
        warnings=list(trip.warnings),
        issues=list(trip.issues),
        missing_fields=list(trip.missing_fields),
        clarification=trip.clarification,
        active_run_id=trip.active_run_id,
        resumable_run_id=trip.resumable_run_id,
        created_at=trip.created_at,
        updated_at=trip.updated_at,
    )


def _apply_trip(row: TripRow, trip: TripRecord) -> None:
    row.user_id = trip.user_id
    row.title = trip.title
    row.status = trip.status
    row.request = trip.request
    row.draft = trip.draft
    row.plan = trip.plan
    row.plan_version = trip.plan_version
    row.tool_results = trip.tool_results
    row.budget = trip.budget
    row.warnings = list(trip.warnings)
    row.issues = list(trip.issues)
    row.missing_fields = list(trip.missing_fields)
    row.clarification = trip.clarification
    row.active_run_id = trip.active_run_id
    row.resumable_run_id = trip.resumable_run_id


def _trip_record(row: TripRow) -> TripRecord:
    return TripRecord(
        id=row.id,
        user_id=row.user_id,
        title=row.title,
        status=row.status,
        request=row.request,
        draft=row.draft,
        plan=row.plan,
        plan_version=row.plan_version,
        tool_results=row.tool_results or {},
        budget=row.budget,
        warnings=list(row.warnings or []),
        issues=list(row.issues or []),
        missing_fields=list(row.missing_fields or []),
        clarification=row.clarification,
        active_run_id=row.active_run_id,
        resumable_run_id=row.resumable_run_id,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _run_row(run: RunRecord) -> RunRow:
    return RunRow(
        id=run.id,
        trip_id=run.trip_id,
        status=run.status,
        mode=run.mode,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error=run.error,
        error_code=run.error_code,
        metrics=run.metrics,
        state=run.state,
        checkpoint_thread_id=run.checkpoint_thread_id,
        changed_days=list(run.changed_days),
    )


def _apply_run(row: RunRow, run: RunRecord) -> None:
    row.trip_id = run.trip_id
    row.status = run.status
    row.mode = run.mode
    row.started_at = run.started_at
    row.finished_at = run.finished_at
    row.error = run.error
    row.error_code = run.error_code
    row.metrics = run.metrics
    row.state = run.state
    row.checkpoint_thread_id = run.checkpoint_thread_id
    row.changed_days = list(run.changed_days)


def _run_record(row: RunRow) -> RunRecord:
    return RunRecord(
        id=row.id,
        trip_id=row.trip_id,
        status=row.status,
        mode=row.mode,
        started_at=_aware(row.started_at),
        finished_at=_aware(row.finished_at) if row.finished_at else None,
        error=row.error,
        error_code=row.error_code,
        metrics=row.metrics,
        state=row.state,
        checkpoint_thread_id=row.checkpoint_thread_id,
        changed_days=list(row.changed_days or []),
    )
