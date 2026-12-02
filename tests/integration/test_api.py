from __future__ import annotations

import json
import threading
import time
from typing import Any

import httpx
import uvicorn
from fastapi.testclient import TestClient

from tests.support.plan_cases import itinerary
from tests.support.providers import FakeLLM, poi_provider, weather_provider
from travel_agent.api.app import create_app
from travel_agent.config import Settings
from travel_agent.graph.builder import build_trip_graph
from travel_agent.services.store import InMemoryTripStore


REQUEST = {
    "city": "杭州",
    "start_date": "2026-12-02",
    "days": 3,
    "budget_yuan": 2000,
    "preferences": ["自然风景"],
    "pace": "relaxed",
    "notes": [],
}


def _client(responses: list[dict[str, Any] | Exception]) -> tuple[TestClient, Any]:
    llm = FakeLLM(responses)

    def factory(sink, metrics):
        return build_trip_graph(
            llm,
            weather=weather_provider(),
            poi=poi_provider(),
            max_attempts=2,
            max_plan_attempts=2,
            metrics=metrics,
            sink=sink,
        )

    app = create_app(
        settings=Settings(
            sse_heartbeat_seconds=0.05,
            max_concurrent_runs=2,
        ),
        store=InMemoryTripStore(),
        graph_factory=factory,
    )
    return TestClient(app), llm


def _wait_for(
    client: TestClient,
    trip_id: str,
    statuses: set[str],
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/trips/{trip_id}")
        assert response.status_code == 200
        snapshot = response.json()
        if snapshot["status"] in statuses:
            return snapshot
        time.sleep(0.02)
    raise AssertionError(f"行程没有在 {timeout}s 内进入 {statuses}，最后状态：{snapshot['status']}")


def test_create_trip_runs_in_background_and_returns_snapshot() -> None:
    client, _ = _client([REQUEST, itinerary()])
    with client:
        response = client.post("/trips", json={"text": "12月2日去杭州三天，预算两千"})
        assert response.status_code == 202
        created = response.json()
        assert created["status"] == "running"

        snapshot = _wait_for(client, created["trip_id"], {"planned"})

        assert snapshot["plan"]["city"] == "杭州"
        assert snapshot["plan_version"] == 1
        assert snapshot["request"]["budget_yuan"] == 2000
        assert [message["role"] for message in snapshot["messages"]] == ["user", "assistant"]
        assert snapshot["messages"][-1]["kind"] == "plan"

        plans = client.get(f"/trips/{created['trip_id']}/plans")
        assert plans.status_code == 200
        assert plans.json()[0]["version"] == 1


def test_clarification_can_be_continued_without_repeating_the_whole_request() -> None:
    partial = {**REQUEST, "start_date": None}
    client, llm = _client([partial, REQUEST, itinerary()])
    with client:
        created = client.post(
            "/trips",
            json={"text": "我想去杭州旅游三天，预算2000元，喜欢自然风景。"},
        ).json()
        first = _wait_for(
            client,
            created["trip_id"],
            {"needs_clarification"},
        )
        assert first["missing_fields"] == ["start_date"]
        assert first["clarification"]

        response = client.post(
            f"/trips/{created['trip_id']}/messages",
            json={"text": "2026年12月2日出发"},
        )
        assert response.status_code == 202
        second = _wait_for(client, created["trip_id"], {"planned"})

        assert second["plan"]["city"] == "杭州"
        assert second["plan_version"] == 1
        assert len(llm.calls) == 3
        assert "已有需求草稿" in llm.calls[1]["user_prompt"]


def test_invalid_and_missing_resources_have_stable_status_codes() -> None:
    client, _ = _client([])
    with client:
        assert client.post("/trips", json={"text": ""}).status_code == 422
        assert client.get("/trips/not-found").status_code == 404
        assert client.get("/trips/not-found/plans").status_code == 404
        assert client.get("/trips/not-found/events").status_code == 404


def test_health_does_not_call_model() -> None:
    client, llm = _client([])
    with client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["database"] == "ok"
        assert llm.calls == []


def test_question_keeps_planned_status_and_plan_version() -> None:
    client, _ = _client(
        [
            REQUEST,
            itinerary(),
            {"intent": "question", "reason": "用户询问天气"},
            {"answer": "第 2 天多云，建议带伞。"},
        ]
    )
    with client:
        created = client.post(
            "/trips",
            json={"text": "12月2日去杭州三天，预算两千"},
        ).json()
        planned = _wait_for(client, created["trip_id"], {"planned"})
        version_before = planned["plan_version"]

        response = client.post(
            f"/trips/{created['trip_id']}/messages",
            json={"text": "第2天天气怎么样？"},
        )
        assert response.status_code == 202
        answered = _wait_for(client, created["trip_id"], {"planned"})

        assert answered["status"] == "planned"
        assert answered["plan_version"] == version_before
        assert answered["plan"] == planned["plan"]
        assert answered["messages"][-1]["content"] == "第 2 天多云，建议带伞。"


class BlockingGraph:
    def __init__(self, release: threading.Event) -> None:
        self.release = release

    def invoke(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.release.wait(3)
        return state


def test_message_returns_conflict_while_a_run_is_active() -> None:
    release = threading.Event()
    graph = BlockingGraph(release)
    app = create_app(
        settings=Settings(sse_heartbeat_seconds=0.05),
        store=InMemoryTripStore(),
        graph_factory=lambda sink, metrics: graph,
    )
    with TestClient(app) as client:
        created = client.post("/trips", json={"text": "去杭州三天"}).json()
        response = client.post(
            f"/trips/{created['trip_id']}/messages",
            json={"text": "顺便加一天"},
        )
        assert response.status_code == 409
        release.set()


def test_sse_stream_replays_node_events_and_ends_with_done() -> None:
    client, _ = _client([REQUEST, itinerary()])
    with client:
        created = client.post(
            "/trips",
            json={"text": "12月2日去杭州三天，预算两千"},
        ).json()
        events: list[dict[str, Any]] = []
        current: dict[str, Any] = {}
        with client.stream(
            "GET",
            f"/trips/{created['trip_id']}/events?run_id={created['run_id']}",
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            for line in response.iter_lines():
                if isinstance(line, bytes):
                    line = line.decode("utf-8")
                if line.startswith("event: "):
                    current["event"] = line[7:]
                elif line.startswith("data: "):
                    current["data"] = json.loads(line[6:])
                elif line == "" and current:
                    events.append(current)
                    if current.get("event") == "done":
                        break
                    current = {}

        names = [event["event"] for event in events]
        assert names[0] == "node_start"
        assert "node_end" in names
        assert names[-1] == "done"
        assert names.count("node_start") == names.count("node_end")
        done = events[-1]["data"]
        assert done["outcome"] == "planned"
        assert done["plan"]["city"] == "杭州"
        assert done["metrics"]["run_id"]


def test_sse_client_disconnect_releases_subscriber() -> None:
    release = threading.Event()
    graph = BlockingGraph(release)
    app = create_app(
        settings=Settings(sse_heartbeat_seconds=0.02),
        store=InMemoryTripStore(),
        graph_factory=lambda sink, metrics: graph,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            log_level="error",
            lifespan="on",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started
    port = server.servers[0].sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    client = httpx.Client(timeout=5.0)
    try:
        created = client.post(
            f"{base_url}/trips",
            json={"text": "去杭州三天"},
        ).json()
        channel = app.state.runner.channels.get(created["run_id"])
        assert channel is not None
        assert channel.subscriber_count == 0

        with client.stream(
            "GET",
            f"{base_url}/trips/{created['trip_id']}/events?run_id={created['run_id']}",
        ) as response:
            assert response.status_code == 200
            next(response.iter_lines())
            assert channel.subscriber_count == 1

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and channel.subscriber_count != 0:
            time.sleep(0.01)
        assert channel.subscriber_count == 0
    finally:
        client.close()
        release.set()
        server.should_exit = True
        thread.join(timeout=5)
