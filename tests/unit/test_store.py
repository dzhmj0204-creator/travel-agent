from __future__ import annotations

from travel_agent.services.store import InMemoryTripStore, MessageRecord, RunRecord, TripRecord


def test_in_memory_store_sequences_messages_and_upserts_plan_versions() -> None:
    store = InMemoryTripStore()
    trip = store.create_trip(TripRecord(title="杭州"))

    first = store.add_message(trip.id, MessageRecord(role="user", content="你好"))
    second = store.add_message(trip.id, MessageRecord(role="assistant", content="收到"))

    assert (first.seq, second.seq) == (1, 2)
    assert [item.content for item in store.list_messages(trip.id)] == ["你好", "收到"]

    payload = {"plan_version": 1, "city": "杭州", "days": []}
    store.save_plan(trip.id, payload, status="planned", changed_days=[0, 1])
    store.save_plan(trip.id, payload, status="planned", changed_days=[0, 1])

    plans = store.list_plans(trip.id)
    assert len(plans) == 1
    assert plans[0].version == 1
    assert store.get_trip(trip.id).plan_version == 1


def test_in_memory_store_marks_running_runs_interrupted() -> None:
    store = InMemoryTripStore()
    trip = store.create_trip(TripRecord())
    run = store.create_run(RunRecord(trip_id=trip.id, status="running"))

    changed = store.mark_stale_runs_interrupted()

    assert len(changed) == 1
    assert store.get_run(run.id).status == "interrupted"
