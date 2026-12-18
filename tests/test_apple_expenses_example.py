from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1] / "examples" / "apple-expenses"


def test_preflight_is_read_only_and_rejects_mismatched_runtime(tmp_path: Path) -> None:
    env = {**os.environ, "SIMBOX_HOME": str(tmp_path)}
    before = sorted(tmp_path.rglob("*"))
    proc = subprocess.run(
        [sys.executable, str(ROOT / "preflight.py"), "--runtime", "27.3", "--json"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["side_effects"] is False
    assert sorted(tmp_path.rglob("*")) == before


def test_offline_runner_records_expense_contract(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "runner.py"), "--offline", "--output", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    receipt = json.loads(proc.stdout)
    assert receipt["live_claim"] is False
    assert receipt["assertions"] == {
        "ids": ["coffee", "lunch"],
        "amounts": ["4.50", "12.00"],
        "pending": 2,
        "reconnect": True,
        "retry": True,
    }
    files = list(tmp_path.glob("receipt.*.json"))
    assert len(files) == 1
    assert files[0].stat().st_mode & 0o777 == 0o600
