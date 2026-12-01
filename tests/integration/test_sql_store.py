from __future__ import annotations

from pathlib import Path

from travel_agent.persistence.repository import SqlTripStore
from travel_agent.services.store import MessageRecord, RunRecord, TripRecord


def _store(tmp_path: Path) -> SqlTripStore:
    store = SqlTripStore(
        f"sqlite:///{(tmp_path / 'store.sqlite').as_posix()}",
        create_schema=True,
    )
    store.ping()
    return store


def test_sql_store_matches_trip_store_contract(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        trip = store.create_trip(TripRecord(title="杭州", status="ready"))
        assert store.get_trip(trip.id) is not None
        assert [item.id for item in store.list_trips()] == [trip.id]

        trip.status = "planned"
        saved = store.save_trip(trip)
        assert saved.status == "planned"
        assert store.get_trip(trip.id).status == "planned"

        first = store.add_message(
            trip.id,
            MessageRecord(role="user", kind="request", content="去杭州"),
        )
        second = store.add_message(
            trip.id,
            MessageRecord(role="assistant", kind="plan", content="已生成"),
        )
        assert (first.seq, second.seq) == (1, 2)
        assert [item.role for item in store.list_messages(trip.id)] == [
            "user",
            "assistant",
        ]
    finally:
        store.close()


def test_sql_store_upserts_plan_by_trip_and_version(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        trip = store.create_trip(TripRecord(title="杭州"))
        plan = {"plan_version": 1, "city": "杭州", "days": []}
        store.save_plan(trip.id, plan, status="planned", changed_days=[0, 1, 2])
        store.save_plan(
            trip.id,
            {**plan, "city": "杭州（更新）"},
            status="degraded",
            changed_days=[1],
        )

        plans = store.list_plans(trip.id)
        assert len(plans) == 1
        assert plans[0].status == "degraded"
        assert plans[0].payload["city"] == "杭州（更新）"
        assert plans[0].changed_days == [1]

        refreshed = store.get_trip(trip.id)
        assert refreshed.plan_version == 1
        assert refreshed.plan["city"] == "杭州（更新）"
    finally:
        store.close()


def test_sql_store_updates_runs_and_marks_stale(tmp_path: Path) -> None:
    store = _store(tmp_path)
    try:
        trip = store.create_trip(TripRecord(title="杭州"))
        run = store.create_run(
            RunRecord(trip_id=trip.id, status="running", checkpoint_thread_id="t1")
        )
        run.status = "completed"
        run.metrics = {"elapsed_ms": 10}
        run.changed_days = [1]
        store.save_run(run)

        loaded = store.get_run(run.id)
        assert loaded is not None
        assert loaded.status == "completed"
        assert loaded.metrics == {"elapsed_ms": 10}
        assert loaded.changed_days == [1]
        assert store.get_latest_run(trip.id).id == run.id

        blocked = store.create_run(RunRecord(trip_id=trip.id, status="queued"))
        changed = store.mark_stale_runs_interrupted()
        assert [item.id for item in changed] == [blocked.id]
        assert store.get_run(blocked.id).status == "interrupted"
    finally:
        store.close()
