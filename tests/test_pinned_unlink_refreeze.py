"""Inject drift after the refreeze write using only temporary proc and cgroup trees."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from simbox.errors import IphoneBridgeError
from simbox.paths import SimboxPaths
from simbox.turbo import NativeTurboClient, freeze, pool


@pytest.mark.parametrize(
    "case",
    [
        "match",
        "join",
        "generation",
        "before_refreeze",
        "moved",
        "replacement",
        "unavailable",
        "rollback_failed",
    ],
)
def test_unlink_refreeze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    proc, cg = tmp_path / "proc", tmp_path / "cg"
    group = cg / "x86sim-phone.scope"
    group.mkdir(parents=True)
    control = group / "cgroup.freeze"
    control.write_text("1\n")
    events = group / "cgroup.events"
    events.write_text("frozen 0\n")
    members = group / "cgroup.procs"
    pid = next(i for i in range(70001, 70004) if i not in {os.getpid(), os.getppid()})
    members.write_text(f"{pid}\n")
    folder = proc / str(pid)
    folder.mkdir(parents=True)
    (folder / "status").write_text(f"Uid:\t{os.geteuid()}\nThreads:\t1\n")
    stat = folder / "stat"
    stat.write_text(f"{pid} (sim) S " + "0 " * 16 + "1 0 555\n")
    (folder / "cgroup").write_text(f"0::/{group.name}\n")
    pin = (control, group.stat().st_dev, group.stat().st_ino)
    uuid = "00000000-1111-2222-3333-444444444444"
    paths = SimboxPaths(tmp_path / "home")
    client = NativeTurboClient(paths=paths)
    record = freeze.FrozenDeviceRecord(
        device="phone",
        method="cgroup_v2",
        frozen_at="2026-01-01T00:00:00Z",
        cgroup_freeze_file=str(control),
        pids=((pid, 555),),
        cgroup_dev=pin[1],
        cgroup_ino=pin[2],
        device_uuid=uuid,
        pinned_cgroup=True,
    )
    state = paths.native_freeze_dir / "phone.json"
    state.parent.mkdir(parents=True)
    pool.atomic_write_json(state, record.to_dict())
    original = state.read_bytes()
    unlink = Path.unlink

    def fail_state(path: Path, missing_ok: bool = False) -> None:
        if path == state:
            assert control.read_text() == "0\n"
            if case == "before_refreeze":
                stat.unlink()
            raise PermissionError
        unlink(path, missing_ok=missing_ok)

    wait = freeze._wait_cgroup_frozen
    write = os.write

    def confirm(fd: int, *, timeout: float) -> bool:
        assert control.read_text() == "1\n"
        if case in {"join", "rollback_failed"}:
            members.write_text(f"{pid}\n70009\n")
        elif case == "generation":
            stat.write_text(stat.read_text().replace("555", "556"))
        elif case == "moved":
            (folder / "cgroup").write_text("0::/other\n")
        events.write_text("frozen 1\n")
        assert wait(fd, timeout=timeout)
        if case == "replacement":
            group.rename(tmp_path / "old")
            group.mkdir()
            control.write_text("replacement")
            members.write_text(f"{pid}\n")
            events.write_text("frozen 1\n")
        elif case == "unavailable":
            events.unlink()
        elif case == "rollback_failed":

            def refuse_zero(target: int, data: bytes) -> int:
                if data == b"0\n":
                    raise PermissionError
                return write(target, data)

            monkeypatch.setattr(os, "write", refuse_zero)
        return True

    monkeypatch.setattr(Path, "unlink", fail_state)
    monkeypatch.setattr(freeze, "_wait_cgroup_frozen", confirm)
    monkeypatch.setattr(
        pool, "_finalize_in_place_invalidation", Mock(return_value=("failed", PermissionError()))
    )
    with pytest.raises(IphoneBridgeError) as error:
        client.thaw_device(
            "phone",
            expected_uuid=uuid,
            expected_record=record,
            expected_cgroup=pin,
            proc_root=proc,
            cgroup_root=cg,
        )
    assert state.read_bytes() == original
    intents = list(state.parent.glob(f".*{pool.THAW_INTENT_SUFFIX}"))
    if case == "match":
        assert "re-frozen to match" in str(error.value)
        assert control.read_text() == "1\n"
        assert not intents
        return
    assert "re-frozen to match" not in str(error.value)
    assert "quarantine" in error.value.hint
    assert intents
    assert error.value.thaw_left_running is None
    if case == "replacement":
        assert control.read_text() == "replacement"
        assert (tmp_path / "old/cgroup.freeze").read_text() == "0\n"
    else:
        assert control.read_text() == ("1\n" if case == "rollback_failed" else "0\n")
