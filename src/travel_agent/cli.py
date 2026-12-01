from __future__ import annotations

import argparse
import json
from typing import Any

from travel_agent.config import get_settings
from travel_agent.graph.builder import build_trip_graph
from travel_agent.graph.state import create_initial_state
from travel_agent.services.llm import LLMClient, OllamaClient, create_llm_client


EXIT_CODES = {
    "ready": 0,
    "needs_clarification": 2,
    "failed": 1,
}


def _public_output(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": state.get("status", "failed"),
        "request": state.get("request"),
        "missing_fields": state.get("missing_fields", []),
        "clarification": state.get("clarification"),
        "errors": state.get("errors", []),
        "trace": state.get("trace", []),
    }


def run(text: str, *, llm: LLMClient, max_attempts: int) -> dict[str, Any]:
    graph = build_trip_graph(llm, max_attempts=max_attempts)
    return graph.invoke(create_initial_state(text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="智能旅行助手需求解析 CLI")
    parser.add_argument("--text", help="待解析的旅行需求")
    args = parser.parse_args(argv)

    text = args.text if args.text is not None else input("请输入旅行需求：")
    llm: LLMClient | None = None

    try:
        settings = get_settings()
        llm = create_llm_client(settings)
        state = run(
            text,
            llm=llm,
            max_attempts=settings.llm_max_attempts,
        )
        output = _public_output(state)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return EXIT_CODES.get(output["status"], 1)
    except Exception as exc:
        output = {
            "status": "failed",
            "request": None,
            "missing_fields": [],
            "clarification": None,
            "errors": [f"{type(exc).__name__}: {exc}"],
            "trace": [],
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 1
    finally:
        if isinstance(llm, OllamaClient):
            llm.close()


if __name__ == "__main__":
    raise SystemExit(main())
