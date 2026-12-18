from __future__ import annotations

from dataclasses import replace

import pytest

from simbox.fabric.regression import Observation, Probe, bisect_regression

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
    from hashlib import sha256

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
