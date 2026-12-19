from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_expense_fork_identity import DOCUMENTS, FILES
from test_expense_handoff import BUILD, digest, produce

from simbox.deploy.expense_fork import cleanup_expense_fork, create_expense_fork
from simbox.fabric.expense_handoff import ExpenseApproval
from simbox.fabric.handoff import request_digest
from simbox.fabric.mesh_protocol import MeshOperationError
from simbox.fabric.state_fork import checkpoint_simstate
from simbox.paths import SimboxPaths


@pytest.fixture
def operation(tmp_path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    lock = os.open(tmp_path, os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        seed = produce(SimboxPaths(home=tmp_path))
        approval = ExpenseApproval(BUILD, digest(seed))
        request: dict[str, Any] = dict(
            version=2,
            project_id="demo",
            target_id="coffee",
            node_id="node",
            enrollment_id="a" * 32,
            lease_generation=1,
            op_id="op-" + "b" * 32,
            source_rev=BUILD.source_revision,
            artifact_id=digest(seed),
            expires_at=2100000000,
            descriptor=approval.descriptor(),
        )
        request["request_digest"] = request_digest(request)
        owned = create_expense_fork(tmp_path, seed, approval)
        journal = json.dumps(
            dict(request=request, phase="fork", result="completed", owned=owned), indent=2
        )
        assert len(journal.encode()) < 8192
        (tmp_path / "fork.json").write_text(journal)
        yield lock, request
    finally:
        os.close(lock)


@pytest.mark.parametrize(
    "member", [*FILES, "state-forks/coffee/state.json", "state-forks/coffee/fork.json"]
)
def test_recycled_inode(tmp_path: Path, operation: tuple[int, dict[str, Any]], member: str) -> None:
    slot = tmp_path / "expenses"
    target = slot / member
    data = target.read_bytes()
    target.unlink()
    target.write_bytes(data)
    # Model immediate inode reuse even on filesystems with monotonic allocation.
    journal = tmp_path / "fork.json"
    saved = json.loads(journal.read_bytes())
    saved["owned"][member] = [target.stat().st_dev, target.stat().st_ino]
    journal.write_text(json.dumps(saved))
    before = set(tmp_path.rglob("*"))
    with pytest.raises(MeshOperationError):
        cleanup_expense_fork(tmp_path, *operation)
    assert set(tmp_path.rglob("*")) == before
    assert target.read_bytes() == data


@pytest.mark.parametrize("damage", ["extra", "symlink", "alias", "missing", "legacy", "swapped"])
def test_invalid_evidence(
    tmp_path: Path, operation: tuple[int, dict[str, Any]], damage: str
) -> None:
    refs = tmp_path / "expense-links"
    pin = refs / "permission.json"
    target = tmp_path / "expenses" / DOCUMENTS / pin.name
    if damage == "extra":
        (refs / "unexpected").touch()
    elif damage == "alias":
        (tmp_path / "alias").hardlink_to(target)
    elif damage == "legacy":
        journal = tmp_path / "fork.json"
        saved = json.loads(journal.read_bytes())
        del saved["owned"][refs.name]
        journal.write_text(json.dumps(saved))
    elif damage == "swapped":
        other = refs / "expenses.json"
        pin.rename(tmp_path / "swap")
        other.rename(pin)
        (tmp_path / "swap").rename(other)
    else:
        pin.unlink()
        if damage == "symlink":
            pin.symlink_to(target)
    before = set(tmp_path.rglob("*"))
    with pytest.raises((MeshOperationError, OSError)):
        cleanup_expense_fork(tmp_path, *operation)
    assert set(tmp_path.rglob("*")) == before


def test_checkpoint_and_cleanup(tmp_path: Path, operation: tuple[int, dict[str, Any]]) -> None:
    slot = tmp_path / "expenses"
    target = slot / DOCUMENTS / "expenses.json"
    target.write_bytes(b"[]")
    assert (tmp_path / "expense-links" / target.name).samefile(target)
    checkpoint_simstate(
        SimboxPaths(home=slot),
        tmp_path / "edited.simstate",
        name="coffee",
        parent=slot / "parent.simstate",
        parent_sha256=operation[1]["artifact_id"],
    )
    cleanup_expense_fork(tmp_path, *operation)
    assert not slot.exists()
    assert not (tmp_path / "expense-links").exists()
