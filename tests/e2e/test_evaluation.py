from __future__ import annotations

from pathlib import Path

import pytest

from travel_agent.evaluation.report import write_reports
from travel_agent.evaluation.runner import run_all, run_scenario
from travel_agent.evaluation.scenarios import SCENARIOS
from travel_agent.evaluation.types import EvaluationSummary


@pytest.fixture(scope="module")
def evaluation() -> EvaluationSummary:
    return run_all()


def test_all_scenarios_pass(evaluation: EvaluationSummary) -> None:
    failures = [
        (
            result.scenario_id,
            [item.name for item in result.checks if not item.passed],
        )
        for result in evaluation.results
        if not result.passed
    ]
    assert evaluation.total >= 20
    assert evaluation.failed == 0, failures
    assert evaluation.pass_rate == 1.0


def test_scenario_set_covers_four_dimensions(evaluation: EvaluationSummary) -> None:
    assert set(evaluation.by_category()) == {
        "需求理解",
        "计划质量",
        "多轮对话",
        "故障恢复",
    }
    for result in evaluation.results:
        assert len(result.checks) >= 3, result.scenario_id


def test_reports_contain_summary_and_failure_method(
    evaluation: EvaluationSummary,
    tmp_path: Path,
) -> None:
    markdown_path, json_path = write_reports(
        evaluation,
        tmp_path,
        label="test",
    )

    markdown = markdown_path.read_text(encoding="utf-8")
    payload = json_path.read_text(encoding="utf-8")

    assert "旅行助手端到端评估报告" in markdown
    assert "通过率" in markdown
    assert "-test" in markdown_path.parent.name
    assert f'"total": {evaluation.total}' in payload
    assert "scenario_id" in payload


def test_scenario_execution_is_repeatable() -> None:
    scenario = SCENARIOS[0]
    first = run_scenario(scenario)
    second = run_scenario(scenario)

    assert first.passed and second.passed
    assert first.outcome == second.outcome
    assert [item.name for item in first.checks] == [
        item.name for item in second.checks
    ]
