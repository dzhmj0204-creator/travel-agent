from __future__ import annotations

import argparse
import json
from typing import Any

from travel_agent.config import get_settings
from travel_agent.graph.builder import build_request_graph, build_trip_graph
from travel_agent.graph.state import create_initial_state
from travel_agent.observability.metrics import RunMetrics
from travel_agent.services.llm import LLMClient, OllamaClient, create_llm_client
from travel_agent.tools.amap_poi import build_poi_provider
from travel_agent.tools.poi import PoiProvider
from travel_agent.tools.weather import OpenMeteoWeatherProvider


def _public_output(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": state.get("status", "failed"),
        "request": state.get("request"),
        "missing_fields": state.get("missing_fields", []),
        "clarification": state.get("clarification"),
        "errors": state.get("errors", []),
        "trace": state.get("trace", []),
    }


def _tool_summary(state: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for name, result in state.get("tool_results", {}).items():
        summary[name] = {
            "ok": result.get("ok"),
            "error_code": result.get("error_code"),
            "message": result.get("message"),
            "latency_ms": result.get("latency_ms"),
            "source": result.get("source"),
        }
    return summary


def _plan_output(
    state: dict[str, Any],
    metrics: RunMetrics | None,
) -> dict[str, Any]:
    return {
        **_public_output(state),
        "plan_status": state.get("plan_status", "not_started"),
        "plan": state.get("plan"),
        "warnings": state.get("warnings", []),
        "issues": state.get("issues", []),
        "tools": _tool_summary(state),
        "metrics": metrics.to_dict() if metrics is not None else None,
    }


def _exit_code(state: dict[str, Any], *, planning: bool) -> int:
    status = state.get("status", "failed")
    if status == "needs_clarification":
        return 2
    if status == "failed":
        return 1
    if planning and state.get("plan_status") not in {"planned", "degraded"}:
        return 1
    return 0


def run(
    text: str,
    *,
    llm: LLMClient,
    max_attempts: int,
    weather: OpenMeteoWeatherProvider | None = None,
    poi: PoiProvider | None = None,
    max_plan_attempts: int = 2,
    metrics: RunMetrics | None = None,
) -> dict[str, Any]:
    if weather is not None and poi is not None:
        graph = build_trip_graph(
            llm,
            weather=weather,
            poi=poi,
            max_attempts=max_attempts,
            max_plan_attempts=max_plan_attempts,
            metrics=metrics,
        )
    else:
        graph = build_request_graph(llm, max_attempts=max_attempts)
    return graph.invoke(create_initial_state(text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="智能旅行助手需求解析 CLI")
    parser.add_argument("--text", help="待解析的旅行需求")
    parser.add_argument(
        "--plan",
        action="store_true",
        help="查询天气与景点并生成完整行程",
    )
    args = parser.parse_args(argv)

    text = args.text if args.text is not None else input("请输入旅行需求：")
    llm: LLMClient | None = None
    weather: OpenMeteoWeatherProvider | None = None
    poi: PoiProvider | None = None
    metrics = RunMetrics() if args.plan else None

    try:
        settings = get_settings()
        llm = create_llm_client(settings)
        if args.plan:
            weather = OpenMeteoWeatherProvider()
            poi = build_poi_provider(settings.amap_api_key)
        state = run(
            text,
            llm=llm,
            max_attempts=settings.llm_max_attempts,
            weather=weather,
            poi=poi,
            max_plan_attempts=settings.llm_max_attempts,
            metrics=metrics,
        )
        output = _plan_output(state, metrics) if args.plan else _public_output(state)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return _exit_code(state, planning=args.plan)
    except Exception as exc:
        output = {
            "status": "failed",
            "request": None,
            "missing_fields": [],
            "clarification": None,
            "errors": [f"{type(exc).__name__}: {exc}"],
            "trace": [],
        }
        if args.plan:
            output.update(
                {
                    "plan_status": "failed",
                    "plan": None,
                    "warnings": [],
                    "issues": [],
                    "tools": {},
                    "metrics": metrics.to_dict() if metrics is not None else None,
                }
            )
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 1
    finally:
        if isinstance(llm, OllamaClient):
            llm.close()
        if weather is not None:
            weather.close()
        close_poi = getattr(poi, "close", None)
        if callable(close_poi):
            close_poi()


if __name__ == "__main__":
    raise SystemExit(main())
