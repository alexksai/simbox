from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_find_and_repair_loss(tmp_path: Path) -> None:
    tmp_path = tmp_path / "experiment"
    result = subprocess.run(
        [sys.executable, "-m", "scripts.bisect_expenses"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "PYTHONPATH": "src", "SIMBOX_HOME": str(tmp_path), "LC_ALL": "C"},
        capture_output=True,
        timeout=40,
        check=True,
    )
    assert not list(tmp_path.iterdir())
    report = json.loads(result.stdout)
    assert report["ok"] and report["evidence"] == "synthetic-linux-loopback-http"
    search = report["search"]
    assert search["status"] == "exact"
    assert [search["last_pass"], search["first_fail"]] == report["history"][1:3]
    observations = search["observations"] + report["fix"]
    assert len(observations) == len(report["attempts"]) == 10
    assert len({o["inputs"]["checkpoint_sha256"] for o in observations}) == 1
    assert len({o["inputs"]["assertion_sha256"] for o in observations}) == 1
    assert [o["outcome"] for o in report["fix"]] == ["pass", "pass"]
    for row, obs in zip(report["attempts"], observations, strict=True):
        assert row["revision"] == obs["inputs"]["revision"]
        if row["migration"] == "broken":
            assert obs["outcome"] == "fail"
            assert row["difference"]["id"] == "e-lunch"
            assert row["steps"] == {"reconnect": {"e-coffee": ["4.5"]}}
        else:
            assert obs["outcome"] == "pass"
            assert (
                row["steps"]["reconnect"]
                == row["steps"]["retry"]
                == {"e-coffee": ["4.5"], "e-lunch": ["12.0"]}
            )
    assert 0 < report["first_failure_seconds"] <= report["verified_fix_seconds"]


@pytest.mark.parametrize("fault", ["unavailable", "bad-fix"])
def test_incomplete_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts import bisect_expenses as experiment
    from scripts.replay_expenses import upgrade

    def faulty_upgrade(path: Path, revision: str) -> None:
        if fault == "unavailable" and revision == "broken":
            raise OSError("offline")
        upgrade(path, "broken" if revision == "fixed" else revision)

    monkeypatch.setattr(experiment, "upgrade", faulty_upgrade)
    report = experiment.run(tmp_path)
    assert not report["ok"] and report["verified_fix_seconds"] is None
    assert report["search"]["status"] == ("exact" if fault == "bad-fix" else "inconclusive")
    assert not list(tmp_path.glob(".regression-*"))
