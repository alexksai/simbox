"""Locate a synthetic offline expense loss and verify the repair on Linux."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from decimal import InvalidOperation
from hashlib import sha256
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.compare_expenses import EXPECTED, first_difference, read_history
from scripts.replay_expenses import QUEUE, service, sync, upgrade
from simbox.core.fs import atomic_write_bytes
from simbox.errors import SimboxError
from simbox.fabric.artifacts import ArtifactStore
from simbox.fabric.regression import Observation, Probe, bisect_regression
from simbox.fabric.regression_worker import RestoredAttempt, restored_runner
from simbox.fabric.simstate import create_simstate
from simbox.paths import SimboxPaths

STEPS = ("reconnect", "retry")
ASSERTION = json.dumps(
    {
        "name": "each-expense-synced-once",
        "EUR": {key: str(value) for key, value in EXPECTED.items()},
        "steps": STEPS,
    },
    sort_keys=True,
).encode()


def run(root: Path) -> dict[str, object]:
    start = time.monotonic()
    checkpoint = root / "offline.simstate"
    create_simstate(
        checkpoint,
        name="offline",
        platform="linux",
        bundle_id="org.simbox.expenses",
        files_map={"Documents/pending.json": QUEUE},
        created_at="2026-01-01T00:00:00Z",
    )
    parent = sha256(checkpoint.read_bytes()).hexdigest()
    assertion = sha256(ASSERTION).hexdigest()
    store = ArtifactStore(SimboxPaths(root))
    artifacts = {}
    history = []
    for number, migration in enumerate(("stable", "stable", "broken", "broken", "fixed"), 1):
        revision = sha256(f"expense-fixture-{number}".encode()).hexdigest()
        build = json.dumps({"revision": revision, "migration": migration}).encode()
        source = root / "build.json"
        atomic_write_bytes(source, build, mode=0o600)
        artifacts[revision] = store.put(source).artifact_id
        history.append((revision, sha256(build).hexdigest()))

    attempts: list[dict[str, object]] = []

    def execute(attempt: RestoredAttempt) -> Observation:
        probe = attempt.inputs
        spec = json.loads(attempt.build)
        queue = attempt.state_dir / "files/Documents/pending.json"
        if (
            spec["revision"] != probe.revision
            or attempt.assertion != ASSERTION
            or queue.read_bytes() != QUEUE
        ):
            raise ValueError("unexpected fixture")
        steps = {}
        with service() as port:
            if read_history(port):
                raise ValueError("dirty service")
            upgrade(queue, spec["migration"])
            for step in STEPS:
                if time.monotonic() >= attempt.deadline:
                    raise TimeoutError
                sync(port, queue)
                rows = read_history(port)
                steps[step] = {key: list(map(str, values)) for key, values in rows.items()}
                diff = first_difference(rows)
                if diff:
                    break
        attempts.append(
            {
                "revision": probe.revision,
                "migration": spec["migration"],
                "steps": steps,
                "difference": diff,
                "last_step": step,
                "elapsed_seconds": time.monotonic() - start,
            }
        )
        return Observation(probe, "fail" if diff else "pass")

    runner = restored_runner(
        store, "offline-expenses", artifacts, execute, checkpoint=checkpoint, assertion=ASSERTION
    )
    search = bisect_regression(
        tuple(history[:-1]), checkpoint_sha256=parent, assertion_sha256=assertion, run=runner
    )
    fixed = Probe(*history[-1], parent, assertion)
    repairs = [runner(fixed) for _ in range(2)]
    missing = {"id": "e-lunch", "reason": "missing", "expected_count": 1, "observed_count": 0}
    failures = [row for row in attempts if row["difference"]]
    ok = (
        search.status == "exact"
        and search.last_pass == history[1][0]
        and search.first_fail == history[2][0]
        and len(failures) == 4
        and all(
            row["difference"] == missing and row["last_step"] == "reconnect" for row in failures
        )
        and repairs == [Observation(fixed, "pass")] * 2
        and sha256(checkpoint.read_bytes()).hexdigest() == parent
    )
    return {
        "schema_version": 1,
        "ok": ok,
        "evidence": "synthetic-linux-loopback-http",
        "history": [rev for rev, _ in history[:-1]],
        "search": asdict(search),
        "fix": [asdict(obs) for obs in repairs],
        "attempts": attempts,
        "first_failure_seconds": failures[0]["elapsed_seconds"] if failures else None,
        "verified_fix_seconds": time.monotonic() - start if ok else None,
    }


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        home = SimboxPaths().home
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=home) as tmp:
            report = run(Path(tmp))
    except (
        SimboxError,
        OSError,
        HTTPException,
        ValueError,
        InvalidOperation,
        RecursionError,
    ) as exc:
        json.dump(
            {"ok": False, "type": type(exc).__name__, "error": "incomplete experiment"}, sys.stdout
        )
        return 2
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
