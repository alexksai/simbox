from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from simbox.cli import main
from simbox.errors import FabricError
from simbox.fabric.simstate import (
    SimstateEnvironment,
    SyntheticKeychainItem,
    create_simstate,
    diff_simstates,
    extract_simstate,
    load_simstate,
)
from simbox.fabric.state_fork import checkpoint_simstate, fork_simstate
from simbox.paths import SimboxPaths


def test_checkpoint_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SIMBOX_HOME", str(tmp_path))
    parent = tmp_path / "seed.simstate"
    seed = create_simstate(
        parent,
        name="seed",
        bundle_id="com.example.demo",
        files_map={"Documents/value": b"old"},
        defaults={"blob": b"data"},
        permissions={"camera": "grant"},
        notes="test",
        source_device="demo",
        synthetic_keychain=(SyntheticKeychainItem("test", "user", "invented"),),
        environment=SimstateEnvironment(timezone="UTC"),
    )
    digest = hashlib.sha256(parent.read_bytes()).hexdigest()
    fork = fork_simstate(SimboxPaths(home=tmp_path), parent, name="child", parent_sha256=digest)
    dest = tmp_path / "result.simstate"
    args = [
        "state",
        "checkpoint",
        "child",
        str(dest),
        "--parent",
        str(parent),
        "--parent-sha256",
        digest,
        "--json",
    ]
    value = fork.workspace / "files/Documents/value"
    value.write_bytes(b"new")
    assert main(args) == 0
    output = capsys.readouterr().out
    assert "invented" not in output
    child = load_simstate(dest)
    assert json.loads(output)["state_id"] == child.state_id != seed.state_id
    assert (child.parent_state_id, child.parent_sha256) == (seed.state_id, digest)
    assert child.defaults == seed.defaults and child.permissions == seed.permissions
    assert (
        child.synthetic_keychain == seed.synthetic_keychain
        and child.environment == seed.environment
    )
    assert child.notes == seed.notes and child.source_device == seed.source_device
    assert diff_simstates(parent, dest).modified_files == ("files/Documents/value",)
    extract_simstate(dest, tmp_path / "restored")
    assert (tmp_path / "restored/files/Documents/value").read_bytes() == b"new"
    assert dest.stat().st_mode & 0o777 == 0o400
    saved = dest.read_bytes()
    value.write_bytes(b"later")
    assert main(args) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    assert dest.read_bytes() == saved and hashlib.sha256(parent.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("fault", ["digest", "fork.json", "state.json", "files", "inside", "none"])
def test_checkpoint_integrity(tmp_path: Path, fault: str) -> None:
    paths = SimboxPaths(home=tmp_path)
    parent = tmp_path / "parent"
    create_simstate(parent, name="seed", bundle_id="com.example.demo")
    digest = hashlib.sha256(parent.read_bytes()).hexdigest()
    workspace = fork_simstate(paths, parent, name="child", parent_sha256=digest).workspace
    dest = tmp_path / "out"
    if fault == "digest":
        digest = "0" * 64
    elif fault == "files":
        (workspace / "files").symlink_to(tmp_path)
    elif fault == "inside":
        dest = workspace / "out"
    elif fault != "none":
        (workspace / fault).write_text("{}")
    if fault == "none":
        checkpoint_simstate(paths, dest, name="child", parent=parent, parent_sha256=digest)
        assert diff_simstates(parent, dest).identical
    else:
        with pytest.raises(FabricError):
            checkpoint_simstate(paths, dest, name="child", parent=parent, parent_sha256=digest)
        assert not dest.exists()
    assert not list(tmp_path.glob(".checkpoint-*"))
