from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "tests" / "support" / "checkpoint_worker.py"


def test_checkpoint_resume_skips_completed_nodes(tmp_path: Path) -> None:
    database = tmp_path / "checkpoints.sqlite"
    marker = tmp_path / "trace.txt"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT / "src"), env.get("PYTHONPATH", "")])
    )

    crashed = subprocess.run(
        [sys.executable, str(WORKER), "crash", str(database), str(marker)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert crashed.returncode == 17, crashed.stderr
    assert marker.read_text(encoding="utf-8").splitlines() == ["first"]
    assert database.exists()

    resumed = subprocess.run(
        [sys.executable, str(WORKER), "resume", str(database), str(marker)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert resumed.returncode == 0, resumed.stderr
    assert marker.read_text(encoding="utf-8").splitlines() == [
        "first",
        "middle",
        "finish",
    ]
    result = json.loads(resumed.stdout.strip().splitlines()[-1])
    assert result["done"] is True
    assert result["trace"] == ["first", "middle", "finish"]
