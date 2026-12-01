from __future__ import annotations

import sys
from uuid import uuid4

from travel_agent.config import get_settings
from travel_agent.persistence.repository import SqlTripStore
from travel_agent.services.store import MessageRecord, RunRecord, TripRecord


def main() -> int:
    settings = get_settings()
    database_url = settings.database_url.strip()
    if not database_url:
        print("DATABASE_URL is empty. Run scripts/mysql_start.ps1 first.")
        return 1

    store = SqlTripStore(database_url)
    trip = TripRecord(
        title=f"MySQL smoke {uuid4().hex[:8]}",
        status="ready",
    )
    try:
        store.ping()
        store.create_trip(trip)
        store.add_message(
            trip.id,
            MessageRecord(role="user", kind="request", content="smoke test"),
        )
        plan = {"plan_version": 1, "city": "杭州", "days": []}
        store.save_plan(trip.id, plan, status="planned", changed_days=[0, 1, 2])
        store.save_plan(
            trip.id,
            {**plan, "city": "杭州（smoke）"},
            status="degraded",
            changed_days=[1],
        )
        run = store.create_run(
            RunRecord(trip_id=trip.id, status="running", checkpoint_thread_id="smoke")
        )
        run.status = "completed"
        run.changed_days = [1]
        store.save_run(run)

        loaded = store.get_trip(trip.id)
        plans = store.list_plans(trip.id)
        messages = store.list_messages(trip.id)
        latest = store.get_latest_run(trip.id)
        assert loaded is not None
        assert loaded.plan_version == 1
        assert len(plans) == 1 and plans[0].status == "degraded"
        assert plans[0].payload["city"] == "杭州（smoke）"
        assert [item.seq for item in messages] == [1]
        assert latest is not None and latest.status == "completed"
        print(
            "MySQL smoke ok:",
            {
                "trip_id": trip.id,
                "plan_rows": len(plans),
                "message_rows": len(messages),
                "latest_run": latest.status,
            },
        )
        return 0
    finally:
        store.delete_trip(trip.id)
        store.close()


if __name__ == "__main__":
    sys.exit(main())
