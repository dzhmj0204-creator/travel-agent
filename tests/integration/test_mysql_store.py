from __future__ import annotations

import os

import pytest

from travel_agent.persistence.models import Base
from travel_agent.persistence.repository import SqlTripStore
from travel_agent.services.store import MessageRecord, TripRecord

TEST_URL = os.getenv("TRAVEL_TEST_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not TEST_URL,
    reason="TRAVEL_TEST_DATABASE_URL 未设置",
)


def test_mysql_store_upsert_and_sequence() -> None:
    if "mysql" not in TEST_URL or "_test" not in TEST_URL:
        pytest.skip("只允许对名称含 _test 的 MySQL 测试库执行")
    store = SqlTripStore(TEST_URL)
    try:
        Base.metadata.drop_all(store.engine)
        store.create_schema()
        trip = store.create_trip(TripRecord(title="MySQL 契约"))
        first = store.add_message(
            trip.id,
            MessageRecord(role="user", kind="request", content="你好"),
        )
        second = store.add_message(
            trip.id,
            MessageRecord(role="assistant", kind="text", content="你好"),
        )
        assert (first.seq, second.seq) == (1, 2)

        plan = {"plan_version": 1, "city": "杭州", "days": []}
        store.save_plan(trip.id, plan, status="planned", changed_days=[0])
        store.save_plan(
            trip.id,
            {**plan, "city": "苏州"},
            status="degraded",
            changed_days=[1],
        )
        plans = store.list_plans(trip.id)
        assert len(plans) == 1
        assert plans[0].status == "degraded"
        assert plans[0].payload["city"] == "苏州"
    finally:
        store.delete_trip(trip.id)
        store.close()
