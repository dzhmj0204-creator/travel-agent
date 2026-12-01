from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph


class WorkerState(TypedDict, total=False):
    trace: list[str]
    done: bool


def append_marker(path: Path, value: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{value}\n")


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: checkpoint_worker.py crash|resume DB MARKER")
        return 2
    mode, database, marker = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    connection = sqlite3.connect(str(database), check_same_thread=False)
    saver = SqliteSaver(connection)
    saver.setup()

    def first(state: WorkerState) -> dict[str, Any]:
        append_marker(marker, "first")
        return {"trace": [*state.get("trace", []), "first"]}

    def middle(state: WorkerState) -> dict[str, Any]:
        if mode == "crash":
            os._exit(17)
        append_marker(marker, "middle")
        return {"trace": [*state.get("trace", []), "middle"]}

    def finish(state: WorkerState) -> dict[str, Any]:
        append_marker(marker, "finish")
        return {
            "trace": [*state.get("trace", []), "finish"],
            "done": True,
        }

    builder = StateGraph(WorkerState)
    builder.add_node("first", first)
    builder.add_node("middle", middle)
    builder.add_node("finish", finish)
    builder.add_edge(START, "first")
    builder.add_edge("first", "middle")
    builder.add_edge("middle", "finish")
    builder.add_edge("finish", END)
    graph = builder.compile(checkpointer=saver)
    config = {"configurable": {"thread_id": "checkpoint-worker"}}
    result = graph.invoke(
        None if mode == "resume" else {"trace": []},
        config,
        durability="sync",
    )
    print(json.dumps(result, ensure_ascii=False))
    connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
