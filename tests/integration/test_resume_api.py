from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langgraph.graph import END, START, StateGraph

from travel_agent.api.app import create_app
from travel_agent.config import Settings
from travel_agent.graph.state import TripState
from travel_agent.services.checkpoint import open_checkpointer
from travel_agent.services.store import InMemoryTripStore


class FlakyGraphFactory:
    def __init__(self, checkpointer: Any, marker: Path) -> None:
        self.checkpointer = checkpointer
        self.marker = marker
        self.calls = 0
        self.reached = threading.Event()

    def __call__(self, sink: Any, metrics: Any) -> Any:
        builder = StateGraph(TripState)
        builder.add_node("query_tools", self._query_tools)
        builder.add_node("generate_itinerary", self._generate)
        builder.add_edge(START, "query_tools")
        builder.add_edge("query_tools", "generate_itinerary")
        builder.add_edge("generate_itinerary", END)
        return builder.compile(checkpointer=self.checkpointer)

    def _query_tools(self, state: TripState) -> dict[str, Any]:
        with self.marker.open("a", encoding="utf-8") as handle:
            handle.write("query\n")
        return {"trace": [*state.get("trace", []), "query_tools"]}

    def _generate(self, state: TripState) -> dict[str, Any]:
        self.calls += 1
        if self.calls == 1:
            self.reached.set()
            raise SystemExit("simulate process kill")
        return {
            "status": "ready",
            "plan_status": "planned",
            "plan": {
                "city": "杭州",
                "start_date": "2026-12-02",
                "days": [],
                "budget": {"total_yuan": 0, "budget_limit_yuan": 2000},
                "plan_version": 1,
            },
            "plan_version": 1,
            "trace": [*state.get("trace", []), "generate_itinerary"],
        }


def _wait_for(
    client: TestClient,
    trip_id: str,
    predicate: Any,
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = client.get(f"/trips/{trip_id}").json()
        if predicate(snapshot):
            return snapshot
        time.sleep(0.02)
    raise AssertionError(f"等待超时，最后快照：{snapshot}")


def test_resume_continues_from_checkpoint_without_rerunning_nodes(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "nodes.txt"
    with open_checkpointer(tmp_path / "resume.sqlite") as checkpointer:
        factory = FlakyGraphFactory(checkpointer, marker)
        app = create_app(
            settings=Settings(sse_heartbeat_seconds=0.02),
            store=InMemoryTripStore(),
            graph_factory=factory,
            checkpointer=checkpointer,
        )
        with TestClient(app) as client:
            created = client.post("/trips", json={"text": "去杭州三天"}).json()
            assert factory.reached.wait(5)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                run = app.state.store.get_run(created["run_id"])
                if run is not None and run.status == "running":
                    break
                time.sleep(0.02)
            time.sleep(0.1)
            app.state.service.mark_stale_on_startup()

            interrupted = client.get(f"/trips/{created['trip_id']}").json()
            assert interrupted["resumable"] is True
            assert interrupted["status"] == "interrupted"

            resumed = client.post(f"/trips/{created['trip_id']}/resume")
            assert resumed.status_code == 202
            completed = _wait_for(
                client,
                created["trip_id"],
                lambda snapshot: snapshot["status"] == "planned",
            )

            assert completed["plan_version"] == 1
            assert completed["plan"]["city"] == "杭州"
            assert marker.read_text(encoding="utf-8").splitlines() == ["query"]
            assert factory.calls == 2
