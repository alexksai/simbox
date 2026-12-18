"""Exercise the synthetic client contracts over real loopback HTTP."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples/expense-clients"


def run_matrix(candidate: str, code: int, *args: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.client_matrix", "--candidate", candidate, *args],
        cwd=ROOT,
        env={**os.environ, "LC_ALL": "C"},
        timeout=20,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == code, result
    return json.loads(result.stdout)


@pytest.mark.parametrize(("candidate", "code"), [("broken", 1), ("fixed", 0)])
def test_matrix(candidate: str, code: int) -> None:
    report = run_matrix(candidate, code)
    assert report["ok"] is (code == 0)
    assert report["evidence"] == "synthetic-loopback-http"
    assert report["scope"] == "service-only"
    rows = report["results"]
    assert len(rows) == 8
    assert {(row["build"], row["api_revision"], row["workflow"]) for row in rows} == {
        (build, api, workflow)
        for build in ("101", "202")
        for api in ("stable", candidate)
        for workflow in ("list-expenses", "open-expense")
    }
    for row in rows:
        assert (
            row["fixture_sha256"]
            == hashlib.sha256((FIXTURES / f"{row['build']}.json").read_bytes()).hexdigest()
        )
        if (row["build"], row["api_revision"], row["workflow"]) == (
            "101",
            "broken",
            "open-expense",
        ):
            assert row["status"] == "failed"
            assert row["expected"]["amount"] == 450
            assert row["observed"]["amount"] is None
        else:
            assert row["status"] == "passed"
            assert row["observed"] == row["expected"]


def test_missing_and_substituted_build(tmp_path: Path) -> None:
    shutil.copy(FIXTURES / "202.json", tmp_path)
    report = run_matrix("fixed", 1, "--fixtures", str(tmp_path))
    assert not report["ok"]
    missing = [row for row in report["results"] if row["build"] == "101"]
    assert len(missing) == 4
    assert all(
        row["status"] == "untested"
        and row["reason"] == "missing-build"
        and row["fixture_sha256"] is None
        for row in missing
    )
    assert sum(row["status"] == "passed" for row in report["results"]) == 4
    shutil.copy(tmp_path / "202.json", tmp_path / "101.json")
    assert not run_matrix("fixed", 2, "--fixtures", str(tmp_path))["ok"]
