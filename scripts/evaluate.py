from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from travel_agent.evaluation.report import write_reports
from travel_agent.evaluation.runner import run_all


DEFAULT_OUTPUT = os.environ.get(
    "TRAVEL_EVAL_DIR",
    r"D:\Codex\travel-agent\evaluations",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="运行确定性的端到端旅行助手评估场景。",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT,
        help=f"报告输出目录，默认 {DEFAULT_OUTPUT}",
    )
    parser.add_argument(
        "--label",
        default=None,
        help="附加到报告目录名的标签，例如 w5-v1",
    )
    args = parser.parse_args(argv)

    summary = run_all()
    markdown_path, json_path = write_reports(
        summary,
        Path(args.output_dir),
        label=args.label,
    )

    print(
        f"场景 {summary.total} 个，通过 {summary.passed}，失败 {summary.failed}，"
        f"通过率 {summary.pass_rate:.1%}，耗时 {summary.duration_ms} ms"
    )
    for result in summary.results:
        if not result.passed:
            failed = [item.name for item in result.checks if not item.passed]
            print(f"FAIL {result.scenario_id} ({result.outcome}): {failed}")
    print(f"Markdown: {markdown_path}")
    print(f"JSON: {json_path}")
    return 0 if summary.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
