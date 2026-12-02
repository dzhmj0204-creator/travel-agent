from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from travel_agent.evaluation.types import EvaluationSummary, ScenarioResult


def write_reports(
    summary: EvaluationSummary,
    output_dir: Path | str,
    *,
    label: str | None = None,
) -> tuple[Path, Path]:
    base = Path(output_dir)
    timestamp = summary.started_at.astimezone().strftime("%Y%m%d-%H%M%S")
    name = f"{timestamp}-{label}" if label else timestamp
    target = base / name
    target.mkdir(parents=True, exist_ok=True)
    markdown_path = target / "report.md"
    json_path = target / "report.json"
    markdown_path.write_text(render_markdown(summary), encoding="utf-8")
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        **summary.to_dict(),
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return markdown_path, json_path


def render_markdown(summary: EvaluationSummary) -> str:
    lines = [
        "# 旅行助手端到端评估报告",
        "",
        f"- 生成时间：{summary.started_at.astimezone().isoformat(timespec='seconds')}",
        f"- 场景数：{summary.total}",
        f"- 通过：{summary.passed}",
        f"- 失败：{summary.failed}",
        f"- 通过率：{summary.pass_rate:.1%}",
        f"- 总耗时：{summary.duration_ms} ms",
        "",
        "## 分类结果",
        "",
        "| 分类 | 场景数 | 通过 | 失败 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for category, bucket in summary.by_category().items():
        lines.append(
            f"| {category} | {bucket['total']} | {bucket['passed']} | {bucket['failed']} |"
        )

    lines.extend(
        [
            "",
            "## 场景明细",
            "",
            "| 场景 | 分类 | 结果 | 业务结果 | 断言 | 耗时 |",
            "| --- | --- | --- | --- | ---: | ---: |",
        ]
    )
    for result in summary.results:
        failed_checks = sum(1 for item in result.checks if not item.passed)
        lines.append(
            f"| `{result.scenario_id}` | {result.category} | "
            f"{'PASS' if result.passed else 'FAIL'} | {result.outcome} | "
            f"{len(result.checks) - failed_checks}/{len(result.checks)} | "
            f"{result.duration_ms} ms |"
        )

    failures = [result for result in summary.results if not result.passed]
    lines.extend(["", "## 失败明细", ""])
    if not failures:
        lines.append("本轮没有失败场景。")
    else:
        for result in failures:
            lines.extend(_failure_section(result))

    lines.extend(
        [
            "",
            "## 失败归因分布",
            "",
        ]
    )
    attribution = _attribution(summary)
    if not attribution:
        lines.append("无。")
    else:
        lines.append("| 归因 | 次数 |")
        lines.append("| --- | ---: |")
        for reason, count in sorted(attribution.items(), key=lambda item: -item[1]):
            lines.append(f"| {reason} | {count} |")

    lines.extend(
        [
            "",
            "## 方法与边界",
            "",
            "- 通过真实 `TripService + TripRunner + LangGraph` 服务链路执行，"
            "模型使用按 Schema 分派的脚本化替身，保证同一场景每次输入、输出一致。",
            "- 天气与景点 Provider 为确定性替身；降级场景分别模拟工具失败与证据不匹配。",
            "- 断言覆盖：业务结果、结构完整性、预算算术、证据补全、重试反馈、"
            "多轮路由、局部重排的逐字段不变性、失败时的旧版本保留。",
            "- 本报告衡量系统编排与业务规则，不等价于真实模型提取质量；"
            "真实模型质量仍应通过 `scripts/check_llm.py` 与人工端到端运行抽样。",
            "- 未覆盖：SSE 时序、MySQL 持久化、HTTPS 与登录，这些分别由既有集成测试与 W3/W4 验收负责。",
            "",
        ]
    )
    return "\n".join(lines)


def _failure_section(result: ScenarioResult) -> list[str]:
    lines = [
        f"### `{result.scenario_id}`",
        "",
        f"- 分类：{result.category}",
        f"- 描述：{result.description}",
        f"- 业务结果：{result.outcome}",
        f"- 轮次结果：{list(result.turn_outcomes)}",
        f"- 模型调用：{dict(result.llm_calls)}",
    ]
    if result.error:
        lines.append(f"- 执行异常：{result.error}")
    lines.extend(["", "失败断言："])
    failed = [item for item in result.checks if not item.passed]
    if not failed:
        lines.append("- 无失败断言，但场景被标记为失败。")
    for item in failed:
        lines.append(f"- `{item.name}`：{item.detail or '无细节'}")
    lines.append("")
    return lines


def _attribution(summary: EvaluationSummary) -> dict[str, int]:
    attribution: dict[str, int] = {}
    for result in summary.results:
        if result.passed:
            continue
        key = result.error or result.category
        if result.error is None:
            failed = [item.name for item in result.checks if not item.passed]
            key = f"{result.category}: {failed[0] if failed else '未知断言'}"
        attribution[key] = attribution.get(key, 0) + 1
    return attribution


def summary_dict(summary: EvaluationSummary) -> dict[str, Any]:
    return summary.to_dict()
