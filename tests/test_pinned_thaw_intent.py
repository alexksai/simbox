"""Pinned thaw retries against synthetic procfs and cgroup files."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from simbox.errors import IphoneBridgeError
from simbox.paths import SimboxPaths
from simbox.turbo import FrozenDeviceRecord, NativeTurboClient, freeze, pool


@pytest.mark.parametrize("prior", ["none", "active", "older-copy", "recovery"])
@pytest.mark.parametrize(
    "stage",
    [
        "missing",
        "intent",
        "identity",
        "syscall",
        "after",
        "drain-os",
        "drain-bridge",
        "denied",
        "publish",
        "cleanup",
        "unreadable",
    ],
)
def test_pinned_thaw_intent(
    tmp_path: Path, prior: str, stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = SimboxPaths(tmp_path / "home")
    client = NativeTurboClient(paths=paths)
    journal = paths.native_freeze_dir
    journal.mkdir(parents=True)
    group = tmp_path / "x86sim-phone.scope"
    group.mkdir()
    control = group / "cgroup.freeze"
    pin = (control, group.stat().st_dev, group.stat().st_ino)
    proc = tmp_path / "proc"
    live, zombie = [p for p in range(70001, 70005) if p not in {os.getpid(), os.getppid()}][:2]
    for pid, mode in [(live, "S"), (zombie, "Z")]:
        folder = proc / str(pid)
        folder.mkdir(parents=True)
        (folder / "status").write_text(f"Uid: {os.geteuid()}\n")
        (folder / "stat").write_text(f"{pid} (fake) {mode} " + "0 " * 16 + "1 0 555\n")
        (folder / "cgroup").write_text(f"0::/{group.name}\n")
    members = group / "cgroup.procs"
    recovery = prior in {"active", "recovery"}
    members.write_text(f"{live}\n{zombie}\n" if recovery else f"{live}\n")
    uuid = "00000000-1111-2222-3333-444444444444"
    record = FrozenDeviceRecord(
        "phone",
        "cgroup_v2",
        "now",
        str(control),
        ((live, 555), (zombie, 555)),
        pin[1],
        pin[2],
        uuid,
        thaw_recovery_needed=prior == "recovery",
        pinned_cgroup=True,
    )
    state = journal / "phone.json"
    raw = json.dumps(record.to_dict()).encode()
    state.write_bytes(raw)
    if prior in {"active", "older-copy"}:
        old = record if prior == "active" else replace(record, pids=((live, 444),))
        copy = state if prior == "active" else journal / "older.json"
        old_raw = json.dumps(old.to_dict()).encode()
        copy.write_bytes(old_raw)
        pool._write_thaw_intent(
            journal,
            clean_dev="phone",
            state_file=state,
            record_sha256=pool.hash_freeze_record_bytes(old_raw),
            record_fingerprint=pool.freeze_record_fingerprint(old),
            device_uuid=uuid,
        )

    if stage == "publish":
        other = replace(record, device="tablet", pids=((live, 333),))
        other_state = journal / "tablet.json"
        other_raw = json.dumps(other.to_dict()).encode()
        other_state.write_bytes(other_raw)
        other_marker = pool._write_thaw_intent(
            journal,
            clean_dev="tablet",
            state_file=other_state,
            record_sha256=pool.hash_freeze_record_bytes(other_raw),
            record_fingerprint=pool.freeze_record_fingerprint(other),
            device_uuid=uuid,
        )
        other_before = other_marker.read_bytes()

    def thaw() -> None:
        client.thaw_device(
            "phone",
            expected_uuid=uuid,
            expected_record=record,
            cgroup_root=tmp_path,
            proc_root=proc,
            expected_cgroup=pin,
        )

    if stage == "unreadable":
        primary, fallback = pool.thaw_intent_paths(journal, "phone")
        fallback.parent.mkdir(exist_ok=True)
        fallback.write_bytes(b"{broken")
        before = primary.read_bytes() if primary.exists() else None
        control.write_text("1\n")
        with pytest.raises(IphoneBridgeError, match="unreadable or corrupt"):
            thaw()
        assert (primary.read_bytes() if primary.exists() else None) == before
        assert fallback.read_bytes() == b"{broken"
        assert control.read_text() == "1\n"
        assert state.read_bytes() == raw
        return

    if stage == "missing":
        with pytest.raises(pool.CgroupGoneError) as failure:
            thaw()
        assert not control.exists()
        assert getattr(failure.value, "thaw_left_running", None) is False
    else:
        control.write_text("1\n")
        interrupt = KeyboardInterrupt()
        original_write = os.write
        original_intent = pool._write_thaw_intent

        def interrupt_intent(*args: Any, **kwargs: Any) -> None:
            original_intent(*args, **kwargs)
            raise interrupt

        def interrupt_identity(*args: object, **kwargs: object) -> None:
            raise interrupt

        def interrupt_write(fd: int, payload: bytes) -> int:
            if payload != b"0\n" or not os.path.samestat(os.fstat(fd), control.stat()):
                return original_write(fd, payload)
            if stage == "denied":
                raise PermissionError("denied")
            if stage == "after":
                original_write(fd, payload)
            raise interrupt

        original_defer = freeze._defer_sigint
        drain_error = OSError("drain") if stage == "drain-os" else IphoneBridgeError("drain")

        @contextmanager
        def fail_drain() -> Iterator[None]:
            with original_defer():
                yield
            if control.read_text() == "0\n":
                raise drain_error

        original_sync = pool.fsync_dir_strict
        syncs = 0

        def fail_sync(path: Path) -> None:
            nonlocal syncs
            syncs += 1
            if syncs <= 2:
                raise OSError(f"sync {syncs}")
            original_sync(path)

        def fail_cleanup(*args: object, **kwargs: object) -> None:
            raise OSError("cleanup")

        with monkeypatch.context() as patch:
            if stage.startswith("drain"):
                patch.setattr(freeze, "_defer_sigint", fail_drain)
                with pytest.raises(type(drain_error)) as drained:
                    thaw()
                assert drained.value is drain_error
                assert control.read_text() == "0\n"
                assert getattr(drained.value, "thaw_left_running", False) is None
                assert state.read_bytes() == raw
                assert pool._index_thaw_intents(journal).guards(state, record, raw)
                return
            if stage == "cleanup":
                patch.setattr(pool, "_restore_prior_thaw_intent_or_clear", fail_cleanup)
            if stage in {"publish", "cleanup"}:
                patch.setattr(pool, "fsync_dir_strict", fail_sync)
            elif stage == "intent":
                patch.setattr(pool, "_write_thaw_intent", interrupt_intent)
            elif stage == "identity":
                patch.setattr(freeze, "_open_dedicated_cgroup_handles", interrupt_identity)
            else:
                patch.setattr(os, "write", interrupt_write)
            if stage in {"publish", "cleanup", "denied"}:
                message = "sync 1.*sync 2" if stage != "denied" else "denied"
                with pytest.raises(IphoneBridgeError, match=message) as failed:
                    thaw()
                error: BaseException = failed.value
            else:
                with pytest.raises(KeyboardInterrupt) as caught:
                    thaw()
                assert caught.value is interrupt
                error = interrupt
        assert control.read_text() == ("0\n" if stage == "after" else "1\n")
        if stage in {"syscall", "after"}:
            assert getattr(error, "thaw_left_running", False) is None
            assert state.read_bytes() == raw
            assert pool._index_thaw_intents(journal).guards(state, record, raw)
            return
        assert getattr(error, "thaw_left_running", None) is False
    assert state.read_bytes() == raw
    index = pool._index_thaw_intents(journal)
    if prior in {"active", "older-copy"}:
        assert copy.read_bytes() == old_raw
        assert index.guards(copy, old, old_raw)
    if stage == "cleanup" and prior == "older-copy":
        assert index.guards(state, record, raw)
        return
    control.write_text("1\n")
    with pytest.raises(IphoneBridgeError, match="requires the pinned cgroup"):
        client.thaw_device("phone", cgroup_root=tmp_path, proc_root=proc)
    assert control.read_text() == "1\n"
    assert state.read_bytes() == raw
    if recovery:
        members.write_text(f"{live}\n")
        with pytest.raises(IphoneBridgeError, match="membership changed"):
            thaw()
        assert control.read_text() == "1\n"
        assert state.read_bytes() == raw
    else:
        thaw()
        assert control.read_text() == "0\n"
        assert not state.exists()
    assert index.guards(state, record, raw) == (prior == "active")
    if stage == "publish":
        assert other_marker.read_bytes() == other_before
        assert pool._index_thaw_intents(journal).guards(other_state, other, other_raw)
