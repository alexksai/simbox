"""Inject membership churn during inventory using only temporary proc and cgroup trees."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import Mock

import pytest

from simbox.errors import IphoneBridgeError
from simbox.paths import SimboxPaths
from simbox.turbo import FrozenDeviceRecord, NativeTurboClient, freeze, pool

UUID = "00000000-1111-2222-3333-444444444444"


@pytest.mark.parametrize(
    "case",
    [
        "join",
        "scope_join",
        "replacement",
        "scope_survivor",
        "promoted_helper",
        "demoted_anchor",
        "exit",
        "unknown_exit",
        "zombie",
        "zombie_unknown",
        "zombie_permission",
        "zombie_threads",
        "zombie_reuse",
        "zombie_foreign",
        "zombie_path",
        "zombie_drift",
        "zombie_unreadable",
        "zombie_listed",
        "callback_loss",
        "reuse",
        "foreign",
        "raw",
        "wrong_uuid",
        "stale_hint",
        "lost_anchor",
        "late",
        "late_loss",
        "stale_identity",
        "save_failed",
        "pin",
        "overflow",
        "inventory",
        "uncertain",
        "rollback_failed",
        "unpinned",
    ],
)
def test_inventory_churn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    proc, cg = tmp_path / "proc", tmp_path / "cg"
    group = cg / "x86sim-phone.scope"
    group.mkdir(parents=True)
    control = group / "cgroup.freeze"
    members = group / "cgroup.procs"
    control.write_text("0")
    (group / "cgroup.events").write_text("frozen 1\n")
    pin = (control, group.stat().st_dev, group.stat().st_ino)
    anchor, helper, newcomer = [
        p for p in range(70001, 70006) if p not in {os.getpid(), os.getppid()}
    ][:3]
    client = NativeTurboClient(paths=SimboxPaths(tmp_path / "home"))
    monkeypatch.setattr(pool, "_stop_verified_pids", Mock(side_effect=AssertionError("fallback")))
    monkeypatch.setattr(os, "kill", Mock(side_effect=AssertionError("host probe")))
    replacement = case in {"replacement", "scope_survivor", "promoted_helper"}
    liveness = Mock(return_value="exited" if case == "exit" or replacement else "unknown")
    monkeypatch.setattr(pool, "probe_pid_liveness_independent", liveness)

    def process(pid: int, start: int, uuid: str, *, foreign: bool = False) -> None:
        directory = proc / str(pid)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "status").write_text(f"Uid:\t{os.geteuid() + int(foreign)}\nThreads:\t1\n")
        (directory / "stat").write_text(f"{pid} (sim) S " + "0 " * 16 + f"1 0 {start}\n")
        (directory / "cgroup").write_text(f"0::/{group.name}\n")
        (directory / "cmdline").write_bytes(f"simhost\0{uuid}\0".encode())
        (directory / "environ").write_bytes(b"LANG=C\0")

    process(anchor, 555, "")
    members.write_text(f"{anchor}\n")
    hints = {anchor: 555}
    if case == "demoted_anchor":
        process(anchor, 555, UUID)
        hints.clear()
    zombie = case.startswith("zombie")
    losing = zombie or case in {"exit", "unknown_exit"}
    if zombie:
        liveness.return_value = {
            "zombie_unknown": "unknown",
            "zombie_permission": "permission_denied",
        }.get(case, "live")
    if losing:
        process(helper, 556, UUID)
        members.write_text(f"{anchor}\n{helper}\n")
        hints[helper] = 556
    if case in {"scope_survivor", "promoted_helper"}:
        process(helper, 556, "")
        members.write_text(f"{anchor}\n{helper}\n")
    if case == "stale_hint":
        hints[helper] = 123
    ps = Mock(side_effect=[([anchor], frozenset({UUID}), hints), ([], frozenset(), {})])
    monkeypatch.setattr(client, "_collect_ps_discovery_hints", ps)
    expected = ((anchor, 555),) if losing else ((anchor, 555), (helper, 556))
    probes = 0

    def zombify() -> None:
        directory = proc / str(helper)
        threads = 2 if case == "zombie_threads" else 1
        start = 777 if case == "zombie_reuse" else 556
        (directory / "stat").write_text(f"{helper} (sim) Z " + "0 " * 16 + f"{threads} 0 {start}\n")
        (directory / "cmdline").write_bytes(b"")
        (directory / "environ").write_bytes(b"")
        if case == "zombie_foreign":
            (directory / "status").write_text(f"Uid: {os.geteuid() + 1}\n")
        if case == "zombie_path":
            (directory / "cgroup").write_text("0::/other.scope\n")
        if case == "zombie_unreadable":
            (directory / "cgroup").unlink()
        if case != "zombie_listed":
            members.write_text(f"{anchor}\n")

    def inventory(device: str, *, timeout: float) -> str:
        nonlocal probes
        probes += 1
        if probes == 2:
            if case == "inventory":
                return UUID.replace("0", "9")
            if zombie:
                zombify()
            elif losing:
                shutil.rmtree(proc / str(helper))
                members.write_text(f"{anchor}\n")
            elif replacement:
                shutil.rmtree(proc / str(anchor))
                process(newcomer, 557, UUID)
                if case == "promoted_helper":
                    process(helper, 556, UUID)
                remaining = "" if case == "replacement" else f"{helper}\n"
                members.write_text(f"{remaining}{newcomer}\n")
            elif case == "demoted_anchor":
                process(anchor, 555, "")
                process(helper, 556, UUID)
                members.write_text(f"{anchor}\n{helper}\n")
            elif case == "reuse":
                process(anchor, 777, UUID)
            elif case == "lost_anchor":
                shutil.rmtree(proc / str(anchor))
                process(helper, 556, "")
                members.write_text(f"{helper}\n")
            else:
                if case == "pin":
                    group.rename(cg / "old")
                    group.mkdir()
                    control.write_text("0")
                    (group / "cgroup.events").write_text("frozen 1\n")
                if case != "raw":
                    process(
                        helper,
                        556,
                        UUID.replace("0", "9")
                        if case == "wrong_uuid"
                        else ""
                        if case == "scope_join"
                        else UUID,
                        foreign=case == "foreign",
                    )
                members.write_text(f"{anchor}\n{helper}\n")
        if probes == 3:
            (provisional,) = client.list_frozen_devices(strict=True)
            assert provisional.pids == expected
            if case == "rollback_failed":
                raise IphoneBridgeError("inventory failed")
        return UUID

    monkeypatch.setattr(client, "_probe_device_uuid", inventory)
    if case == "overflow":
        monkeypatch.setattr(pool, "_MAX_FREEZE_STATE_BYTES", 1)
    if case == "rollback_failed":
        monkeypatch.setattr(client, "_thaw_record_best_effort", Mock(return_value=False))
    discovery = Mock(wraps=pool.discover_device_pids)
    monkeypatch.setattr(pool, "_discover_device_pids", discovery)
    if case == "stale_identity":
        monkeypatch.setattr(pool, "read_proc_uid_state_and_starttime", Mock(return_value=None))
    if case == "zombie_drift":
        read_path = freeze._read_proc_cgroup_v2_relpath

        def change_after_path(
            pid: int, *, proc_root: Path | None = None, raise_on_io_error: bool = False
        ) -> str | None:
            path = read_path(pid, proc_root=proc_root, raise_on_io_error=raise_on_io_error)
            if pid == helper and liveness.called:
                process(helper, 777, UUID)
            return path

        monkeypatch.setattr(freeze, "_read_proc_cgroup_v2_relpath", change_after_path)
    if case == "callback_loss":

        def callback(
            pids: Sequence[tuple[int, int]], root: Path | None, *, reject_zombies: bool = False
        ) -> frozenset[int]:
            zombify()
            return freeze.pinned_freeze_members(pids, root, reject_zombies=reject_zombies)

        monkeypatch.setattr(pool, "pinned_freeze_members", callback)
    real_writer = pool.write_cgroup_freeze_value
    writer = Mock(wraps=real_writer)
    if case in {"uncertain", "save_failed"}:
        writer.side_effect = freeze.CgroupFreezeUncertainError(
            "uncertain", cgroup_dev=pin[1], cgroup_ino=pin[2]
        )
    if case == "save_failed":
        monkeypatch.setattr(pool, "atomic_write_json", Mock(side_effect=OSError("disk full")))
    if case in {"late", "late_loss"}:

        def drift(*args: object, **kwargs: object) -> None:
            members.write_text(f"{anchor}\n" if case == "late_loss" else f"{anchor}\n{helper}\n1\n")
            real_writer(*args, **kwargs)

        writer.side_effect = drift
    monkeypatch.setattr(pool, "_write_cgroup_freeze_value", writer)
    monkeypatch.setattr(pool, "write_cgroup_freeze_value", writer)

    def run() -> FrozenDeviceRecord:
        return client.freeze_device(
            "phone",
            proc_root=proc,
            cgroup_root=cg,
            expected_uuid=UUID,
            exclusive_cgroup=True,
            expected_cgroup=None if case == "unpinned" else pin,
        )

    if case in {"join", "scope_join", "exit", "zombie"}:
        assert run().pids == expected
        assert probes == 3 and ps.call_count == 2
        assert discovery.call_count == 3
        assert discovery.call_args.kwargs["ps_uuid_bound_pids"] == {anchor: 555}
        assert control.read_text() == "1\n"
        if losing:
            liveness.assert_called_once_with(helper)
    elif case == "save_failed":
        with pytest.raises(IphoneBridgeError, match="quarantine"):
            run()
        assert not client.list_frozen_devices(strict=True)
    elif case in {"uncertain", "rollback_failed"}:
        with pytest.raises(IphoneBridgeError, match=r"Uncertain|inventory failed"):
            run()
        (record,) = client.list_frozen_devices(strict=True)
        assert record.thaw_recovery_needed is (case == "uncertain")
        assert record.pids == expected
        if case == "rollback_failed":
            assert control.read_text() == "1\n"
        assert record.device_uuid == UUID
    else:
        with pytest.raises(
            IphoneBridgeError,
            match="original direct UUID" if replacement or case == "demoted_anchor" else None,
        ):
            run()
        assert probes == 2 and ps.call_count == 1
        assert discovery.call_count == (1 if case in {"unpinned", "inventory"} else 2)
        assert control.read_text() == "0"
        assert not client.list_frozen_devices(strict=True)
        assert writer.call_count == int(
            case in {"late", "late_loss", "pin", "unpinned", "callback_loss"}
        )
        return
    writer.assert_called_once()
    assert writer.call_args.kwargs["allowed_pids"] == frozenset(dict(expected))
    assert writer.call_args.kwargs["exact_members"] is True
