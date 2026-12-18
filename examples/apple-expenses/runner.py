#!/usr/bin/env python3
"""Run only the native expense experiment on an approved Apple Silicon Mac."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from preflight import EXPECTED_RUNTIME, Rejected, check, home, require

SUMMARY_FIELDS = {
    "ok",
    "live_claim",
    "side_effects",
    "stage",
    "error",
    "target",
    "utc",
    "revision",
    "runtime",
    "expected_runtime",
    "selected_runtime",
    "available_runtimes",
    "cleanup",
    "duration_seconds",
    "xctest",
    "retention",
    "failure_stage",
    "expected",
    "observed",
    "pending",
    "attempts",
    "missing_tools",
}


def summary(report: dict[str, Any]) -> dict[str, Any]:
    """Return the small allowlisted report safe for stdout."""
    result: dict[str, Any] = {}
    for key in SUMMARY_FIELDS:
        value = report.get(key)
        if value is not None:
            result[key] = value
    return result


def emit(report: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(summary(report), sort_keys=True) + "\n")
    return 0 if report["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="read-only preflight")
    mode.add_argument(
        "--consent", action="store_true", help="create, exercise and delete one simulator"
    )
    parser.add_argument("--runtime", default=EXPECTED_RUNTIME)
    parser.add_argument("--revision", help="approved full Git SHA, required with --consent")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    readiness = check(args.runtime)
    if args.offline:
        return emit(readiness)
    report: dict[str, Any] = {
        **readiness,
        "ok": False,
        "live_claim": False,
        "stage": "preflight",
        "target": "native-iphone-expenses",
        "utc": datetime.now(UTC).isoformat(),
    }
    if not readiness["ok"]:
        return emit(report)
    if args.revision != report["revision"]:
        report["error"] = "supply the approved full checkout SHA with --revision"
        return emit(report)

    from native import Experiment

    from simbox.core.fs import atomic_write_json
    from simbox.errors import SimboxError

    started = time.monotonic()
    try:
        output = (args.output or home() / "apple-expenses-receipts").resolve()
        require(output.is_relative_to(home()), "output outside SIMBOX_HOME")
        output.mkdir(mode=0o700, parents=True, exist_ok=True)
        receipt = output / f"receipt.{uuid4().hex}.json"
        report.update(stage="prepare", side_effects=True)
        atomic_write_json(receipt, report, mode=0o600)
        try:
            with tempfile.TemporaryDirectory(dir=output) as work:
                Experiment(Path(work), report).run()
        except Rejected as exc:
            report["error"] = str(exc)
            report["failure_stage"] = report.get("stage", "unknown")
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            SimboxError,
            subprocess.SubprocessError,
            KeyboardInterrupt,
        ) as exc:
            report["error"] = type(exc).__name__
            report["failure_stage"] = report.get("stage", "unknown")
        else:
            report.update(stage="complete", ok=True, live_claim=True)
        report["duration_seconds"] = round(time.monotonic() - started, 3)
        atomic_write_json(receipt, report, mode=0o600)
    except (OSError, Rejected, SimboxError):
        report.update(ok=False, live_claim=False, error="private receipt unavailable")
    return emit(report)


if __name__ == "__main__":
    raise SystemExit(main())
