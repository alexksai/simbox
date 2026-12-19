"""Exercise pinned identity checks using temporary procfs and cgroup files."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from simbox.errors import IphoneBridgeError
from simbox.paths import SimboxPaths
from simbox.turbo import NativeTurboClient, pool


@pytest.mark.parametrize(
    "case",
    [
        "groups",
        "duplicate",
        "overflow",
        "wrong_pid",
        "zombie",
        "short",
        "bad_start",
        "late",
        "post",
        "thaw",
        "refreeze",
        "stat_overflow",
        "unknown_state",
    ],
)
def test_pinned_proc_identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    pid = next(p for p in range(70001, 70004) if p not in {os.getpid(), os.getppid()})
    uuid = "00000000-1111-2222-3333-444444444444"
    proc = tmp_path / "proc"
    folder = proc / str(pid)
    folder.mkdir(parents=True)
    group = tmp_path / "x86sim-phone.scope"
    group.mkdir()
    control = group / "cgroup.freeze"
    control.write_text("0")
    (group / "cgroup.events").write_text("frozen 1\n")
    (group / "cgroup.procs").write_text(f"{pid}\n")
    pin = (control, group.stat().st_dev, group.stat().st_ino)
    (folder / "cgroup").write_text(f"0::/{group.name}\n")
    (folder / "cmdline").write_bytes(f"simhost\0{uuid}\0".encode())
    (folder / "environ").write_bytes(b"LANG=C\0")
    uid = "Uid:\t" + "\t".join([str(os.geteuid())] * 4) + "\n"
    status = folder / "status"
    groups = "Groups:\t" + "4294967294 " * 65536 + "\n"
    status.write_text(uid + groups)
    stat = folder / "stat"
    raw = f"{pid} (sim) S " + "0 " * 16 + "1 0 555\n"
    stat.write_text(raw)
    client = NativeTurboClient(paths=SimboxPaths(tmp_path / "home"))
    monkeypatch.setattr(os, "kill", Mock(return_value=None))
    monkeypatch.setattr(
        client,
        "_collect_ps_discovery_hints",
        Mock(return_value=([pid], frozenset({uuid}), {pid: 555})),
    )
    monkeypatch.setattr(client, "_probe_device_uuid", Mock(return_value=uuid))
    if case == "duplicate":
        status.write_text(uid + groups + uid)
    elif case == "overflow":
        status.write_text(uid + groups * 2)
    elif case == "wrong_pid":
        stat.write_text(raw.replace(str(pid), str(pid + 1)))
    elif case == "zombie":
        stat.write_text(raw.replace(" S ", " Z ").replace("1 0 555", "2 0 555"))
    elif case == "short":
        stat.write_text(raw.removesuffix("555\n"))
    elif case == "bad_start":
        stat.write_text(raw.replace("555", "555x"))
    elif case == "stat_overflow":
        stat.write_text(raw + "0 " * 2048)
    elif case == "unknown_state":
        stat.write_text(raw.replace(" S ", " Q "))
    elif case == "post":

        def inventory(*args: object, **kwargs: object) -> str:
            if control.read_text() == "1\n":
                status.write_text(uid + groups + uid)
            return uuid

        monkeypatch.setattr(client, "_probe_device_uuid", inventory)
    elif case == "late":
        original = pool.write_cgroup_freeze_value

        def drift(*args: object, **kwargs: object) -> tuple[int, int]:
            status.write_text(uid + groups + uid)
            return original(*args, **kwargs)

        monkeypatch.setattr(pool, "_write_cgroup_freeze_value", drift)

    def freeze_phone() -> pool.FrozenDeviceRecord:
        return client.freeze_device(
            "phone",
            expected_uuid=uuid,
            expected_cgroup=pin,
            exclusive_cgroup=True,
            proc_root=proc,
            cgroup_root=tmp_path,
        )

    if case not in {"groups", "thaw", "refreeze"}:
        with pytest.raises(IphoneBridgeError):
            freeze_phone()
        assert control.read_text() == ("0\n" if case == "post" else "0")
        assert not client.list_frozen_devices(strict=True)
        return
    record = freeze_phone()
    assert control.read_text() == "1\n"

    def thaw_phone() -> None:
        client.thaw_device(
            "phone",
            expected_uuid=uuid,
            expected_record=record,
            expected_cgroup=pin,
            proc_root=proc,
            cgroup_root=tmp_path,
        )

    if case == "refreeze":
        checks = pool._strict_members(pin, record, proc)
        status.write_text(uid + groups + uid)
        with pytest.raises(IphoneBridgeError):
            checks["recheck_members"]()
        return
    if case == "thaw":
        status.write_text(uid + groups + uid)
        with pytest.raises(IphoneBridgeError):
            thaw_phone()
        assert control.read_text() == "1\n"
        assert client.list_frozen_devices(strict=True) == [record]
        return
    thaw_phone()
    assert control.read_text() == "0\n"
    assert not client.list_frozen_devices(strict=True)
