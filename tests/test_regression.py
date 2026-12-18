from __future__ import annotations

import os
import subprocess
import sys
import time
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import which

import pytest

from simbox.fabric.artifacts import ArtifactStore
from simbox.fabric.interop import SimlockLease, list_simlock_leases
from simbox.fabric.regression import Observation, Probe, bisect_regression
from simbox.fabric.regression_worker import leased_runner
from simbox.paths import SimboxPaths

HISTORY = tuple((f"{i:040x}", f"{i:064x}") for i in range(1, 257))
PINS = {"checkpoint_sha256": "a" * 64, "assertion_sha256": "b" * 64}


def test_every_transition() -> None:
    for boundary in range(1, 17):

        def run(probe: Probe, cutoff: int = boundary) -> Observation:
            assert probe.checkpoint_sha256 == PINS["checkpoint_sha256"]
            assert probe.assertion_sha256 == PINS["assertion_sha256"]
            assert probe.build_sha256 == probe.revision.zfill(64)
            return Observation(probe, "pass" if int(probe.revision, 16) <= cutoff else "fail")

        result = bisect_regression(HISTORY[:17], run=run, **PINS)
        assert result.status == "exact"
        assert result.last_pass == HISTORY[boundary - 1][0]
        assert result.first_fail == HISTORY[boundary][0]
        assert len(result.observations) == 34
        assert result.observations[4].inputs.revision == HISTORY[8][0]
        for revision in (result.last_pass, result.first_fail):
            assert sum(o.inputs.revision == revision for o in result.observations) == 2


@pytest.mark.parametrize("gap", ["missing", "retry", "unavailable"])
def test_uncertain_boundary(gap: str) -> None:
    history = list(HISTORY[:5])
    revision = history[2][0]
    if gap == "missing":
        history[2] = (revision, None)
    attempts = 0

    def run(probe: Probe) -> Observation:
        nonlocal attempts
        if probe.revision == revision:
            attempts += 1
            if gap == "unavailable":
                return Observation(probe, "unavailable")
            return Observation(probe, "pass" if attempts == 1 else "fail")
        return Observation(probe, "pass" if probe.revision < revision else "fail")

    result = bisect_regression(tuple(history), run=run, **PINS)
    assert result.status == "range"
    assert result.uncertain == (revision,)
    assert result.last_pass == history[1][0]
    assert result.first_fail == history[3][0]
    assert attempts == (0 if gap == "missing" else 2)


@pytest.mark.parametrize("field", ["revision", "build_sha256", *PINS])
def test_changed_retry_aborts(field: str) -> None:
    calls = 0

    def run(probe: Probe) -> Observation:
        nonlocal calls
        calls += 1
        if calls == 2:
            probe = replace(probe, **{field: "f" * 64})
        return Observation(probe, "pass")

    result = bisect_regression(HISTORY, run=run, **PINS)
    assert result.status == "inconclusive"
    assert result.reason == "inputs changed"
    assert calls == 2


@pytest.mark.parametrize("passes", [set(), set(range(1, 257)), {1, 3, 4, 5}])
def test_no_transition_or_hidden_reversal(passes: set[int]) -> None:
    def run(probe: Probe) -> Observation:
        return Observation(probe, "pass" if int(probe.revision, 16) in passes else "fail")

    result = bisect_regression(HISTORY, run=run, **PINS)
    assert result.status == "inconclusive"
    assert len(result.observations) == 512


@pytest.mark.parametrize(
    "history",
    [
        HISTORY[:1],
        HISTORY + HISTORY[:1],
        HISTORY[:1] * 2,
        (HISTORY[0], ("main", None)),
        (HISTORY[0], (HISTORY[1][0], "bad")),
    ],
)
def test_validate_before_running(history: tuple[tuple[str, str | None], ...]) -> None:
    with pytest.raises(ValueError, match="expected"):
        bisect_regression(history, run=lambda _: pytest.fail("unexpected probe"), **PINS)


def test_restore_and_reuse_verified_synthetic_builds() -> None:
    checkpoint = b"41"
    assertion = b"counter == 42"
    builds = {sha256(blob).hexdigest(): blob for blob in (b"1", b"2")}
    good, bad = builds
    history = tuple((rev, good if i < 3 else bad) for i, (rev, _) in enumerate(HISTORY[:6]))

    def run(probe: Probe) -> Observation:
        increment = builds[probe.build_sha256]
        assert sha256(increment).hexdigest() == probe.build_sha256
        assert sha256(checkpoint).hexdigest() == probe.checkpoint_sha256
        assert sha256(assertion).hexdigest() == probe.assertion_sha256
        counter = int(checkpoint) + int(increment)
        return Observation(probe, "pass" if counter == 42 else "fail")

    result = bisect_regression(
        history,
        checkpoint_sha256=sha256(checkpoint).hexdigest(),
        assertion_sha256=sha256(assertion).hexdigest(),
        run=run,
    )
    assert result.status == "exact"
    assert result.first_fail == history[3][0]


@pytest.mark.parametrize(
    "case",
    ["exact", "missing", "retry", "timeout", "reversal", "tamper", "wrong-id", "manifest", "error"],
)
def test_git_fixture_history(tmp_path: Path, case: str) -> None:
    git_bin = which("git", path=os.defpath)
    if git_bin is None:
        pytest.skip("Git required for checkout integration")
    deadline = time.monotonic() + 30

    def git(*args: str, timeout: float = 5) -> str:
        remaining = deadline - time.monotonic()
        assert remaining > 0, "fixture history exceeded its time budget"
        return subprocess.run(
            [git_bin, "-c", "core.hooksPath=/dev/null", *args],
            cwd=tmp_path,
            env={"LC_ALL": "C", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
            capture_output=True,
            text=True,
            check=True,
            timeout=min(timeout, remaining),
        ).stdout.strip()

    git("init", "--template=")
    fixture = tmp_path / "increment"
    store = ArtifactStore(SimboxPaths(tmp_path / "worker"))
    artifacts: dict[str, str] = {}
    builds: dict[str, str | None] = {}
    for index in range(7):
        broken = index >= 4 or (case == "reversal" and index == 1)
        blob = b"2" if broken else b"1"
        if index == 4:
            blob = b"02"
        fixture.write_bytes(blob)
        git("add", "--", fixture.name)
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            str(index),
        )
        revision = git("rev-parse", "HEAD")
        builds[revision] = sha256(blob).hexdigest()
        artifacts[revision] = store.put(fixture).artifact_id

    revisions = git("rev-list", "--reverse", "HEAD").splitlines()
    assert revisions == list(builds)
    boundary = revisions[4]
    if case == "missing":
        builds[boundary] = None
    checkpoint, expected = b"41", b"42"
    attempts: Counter[str] = Counter()

    if case == "wrong-id":
        artifacts[boundary] = artifacts[revisions[0]]
    if case == "manifest":
        (store.manifests_dir / f"{artifacts[boundary]}.json").write_text("{}")
    grants: set[str] = set()

    def execute(lease: SimlockLease, probe: Probe, blob: bytes, end: float) -> Observation:
        nonlocal deadline
        deadline = min(deadline, end)
        assert lease.resource == "linux-fixture"
        assert lease.lease_id not in grants
        grants.add(lease.lease_id)
        assert [row.lease_id for row in list_simlock_leases(store.paths)] == [lease.lease_id]
        git("checkout", "--detach", probe.revision, "--")
        revision = git("rev-parse", "HEAD")
        assert blob == fixture.read_bytes()
        actual = Probe(
            revision,
            sha256(blob).hexdigest(),
            sha256(checkpoint).hexdigest(),
            sha256(expected).hexdigest(),
        )
        assert actual == probe
        attempts[revision] += 1
        retry = revision == boundary and attempts[revision] == 2
        # Give the retry an exhausted worker budget to exercise a real subprocess timeout.
        expired = retry and case == "timeout"
        if revision == boundary and case == "tamper":
            store.payload_path(artifacts[revision]).write_bytes(b"03")
        if retry and case == "error":
            raise OSError("worker unavailable")
        assert git("show", "HEAD:increment").encode() == blob
        # A fresh isolated interpreter receives only numeric data, never checkout code.
        worker = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-c",
                "import sys; print(sum(map(int, sys.stdin.buffer.read().split())))",
            ],
            input=checkpoint + b" " + blob,
            env={"LC_ALL": "C"},
            capture_output=True,
            check=True,
            timeout=0 if expired else min(5, deadline - time.monotonic()),
        )
        counter = int(worker.stdout)
        if retry and case == "retry":
            counter = int(expected)
        return Observation(actual, "pass" if counter == int(expected) else "fail")

    result = bisect_regression(
        tuple(builds.items()),
        run=leased_runner(store, "linux-fixture", artifacts, execute),
        checkpoint_sha256=sha256(checkpoint).hexdigest(),
        assertion_sha256=sha256(expected).hexdigest(),
    )
    assert not list_simlock_leases(store.paths, include_expired=True)
    expected_attempts = {rev: 2 for rev, build in builds.items() if build is not None}
    if case in ("wrong-id", "manifest"):
        del expected_attempts[boundary]
    if case == "tamper":
        expected_attempts[boundary] = 1
    assert attempts == expected_attempts
    if case == "reversal":
        assert result.status == "inconclusive"
        assert result.reason == "failure followed by a pass"
        assert result.last_pass is result.first_fail is None
    else:
        assert result.last_pass == revisions[3]
        assert result.status == ("exact" if case == "exact" else "range")
        assert result.first_fail == (boundary if case == "exact" else revisions[5])
        assert result.uncertain == (() if case == "exact" else (boundary,))


def test_worker_contention_and_expired_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from simbox.fabric import regression_worker
    from simbox.fabric.interop import acquire_simlock_lease, release_simlock_lease

    store = ArtifactStore(SimboxPaths(tmp_path / "home"))
    source = tmp_path / "increment"
    source.write_bytes(b"1")
    probe = Probe("a" * 40, sha256(b"1").hexdigest(), "b" * 64, "c" * 64)
    pins = {probe.revision: store.put(source).artifact_id}
    now = 10.0
    monkeypatch.setattr(regression_worker, "time", SimpleNamespace(monotonic=lambda: now))
    calls = []

    def execute(lease: SimlockLease, inputs: Probe, data: bytes, deadline: float) -> Observation:
        nonlocal now
        calls.append(deadline)
        now = deadline
        return Observation(inputs, "pass")

    run = leased_runner(store, "busy", pins, execute, timeout_seconds=5)
    other = acquire_simlock_lease(store.paths, "busy", owner="other", prefer_builtin=True)
    assert run(probe).outcome == "unavailable"
    assert not calls
    assert release_simlock_lease(
        store.paths, "busy", owner=other.owner, lease_id=other.lease_id, prefer_builtin=True
    )["released"]
    assert run(probe).outcome == "unavailable"
    assert run(probe).outcome == "unavailable"
    assert calls == [15.0]
    assert not list_simlock_leases(store.paths, include_expired=True)
