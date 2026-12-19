"""Recovery advice follows the persisted record even on an ordinary freeze retry."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from simbox.errors import IphoneBridgeError
from simbox.paths import SimboxPaths
from simbox.turbo import FrozenDeviceRecord, NativeTurboClient


@pytest.mark.parametrize("pinned", [True, False])
def test_recovery_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, pinned: bool
) -> None:
    paths = SimboxPaths(tmp_path)
    client = NativeTurboClient(paths=paths)
    journal = paths.native_freeze_dir
    journal.mkdir(parents=True)
    uuid = "00000000-1111-2222-3333-444444444444"
    record = FrozenDeviceRecord(
        "phone",
        "cgroup_v2",
        "now",
        str(tmp_path / "private.scope/cgroup.freeze"),
        ((70001, 555),),
        123456,
        987654,
        uuid,
        pinned_cgroup=pinned,
    )
    monkeypatch.setattr(client, "_thaw_record_best_effort", Mock(return_value=False))
    client._rollback_freeze(
        record, journal / "phone.json", saved=False, proc_root=None, cgroup_root=None
    )
    warning = next(msg for msg in caplog.messages if "Freeze rollback incomplete" in msg)
    with pytest.raises(IphoneBridgeError, match="already recorded as frozen") as exc:
        client.freeze_device("phone", timeout=1)
    assert exc.value.hint
    for message in (warning, exc.value.hint):
        assert str(tmp_path) not in message
        if pinned:
            assert "simbox turbo thaw" not in message
            for term in (
                "quarantine",
                "same build",
                "thaw_device",
                "original cgroup pin",
                "UUID",
                "matching freeze record",
            ):
                assert term in message
            for private in (uuid, "123456", "987654", "70001"):
                assert private not in message
        else:
            assert "simbox turbo thaw phone" in message
