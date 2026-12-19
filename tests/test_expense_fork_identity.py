from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from test_expense_handoff import BUILD, digest, produce

from simbox.deploy.expense_fork import create_expense_fork
from simbox.fabric.expense_handoff import ExpenseApproval
from simbox.fabric.mesh_protocol import MeshOperationError
from simbox.fabric.state_fork import StateFork, fork_simstate
from simbox.paths import SimboxPaths

DOCUMENTS = "state-forks/coffee/files/Documents/"
FILES = (
    "parent.simstate",
    *(DOCUMENTS + name for name in ("expenses.json", "expenses.xml", "permission.json")),
)


@pytest.mark.parametrize("member", FILES)
def test_replacement_during_hash(tmp_path: Path, member: str) -> None:
    seed = produce(SimboxPaths(home=tmp_path))
    approval = ExpenseApproval(BUILD, digest(seed))
    target = tmp_path / "expenses" / member
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"unverified")

    def substitute(data: bytes) -> str:
        if replacement.exists() and target.read_bytes() == data:
            replacement.replace(target)
        return digest(data)

    with (
        patch("simbox.deploy.expense_fork.digest", substitute),
        pytest.raises(MeshOperationError, match="fork_replaced"),
    ):
        create_expense_fork(tmp_path, seed, approval)
    assert target.read_bytes() == b"unverified"


def test_parent_replaced_while_publishing_last_document(tmp_path: Path) -> None:
    seed = produce(SimboxPaths(home=tmp_path))
    approval = ExpenseApproval(BUILD, digest(seed))
    slot = tmp_path / "expenses"
    parent = slot / "parent.simstate"
    replacement = tmp_path / "replacement"
    replacement.write_bytes(seed)
    original_fchmod = os.fchmod

    def substitute(fd: int, mode: int) -> None:
        original_fchmod(fd, mode)
        last = slot / DOCUMENTS / "permission.json"
        if last.exists() and os.path.samestat(last.stat(), os.fstat(fd)):
            replacement.replace(parent)

    with patch("os.fchmod", substitute), pytest.raises(MeshOperationError, match="fork_replaced"):
        create_expense_fork(tmp_path, seed, approval)
    assert not replacement.exists()
    assert parent.read_bytes() == seed


@pytest.mark.parametrize("member", FILES)
@pytest.mark.parametrize("size", [1, 16385])
def test_reject_changed_content(tmp_path: Path, member: str, size: int) -> None:
    seed = produce(SimboxPaths(home=tmp_path))
    approval = ExpenseApproval(BUILD, digest(seed))
    target = tmp_path / "expenses" / member

    def tamper(*args: Any, **kwargs: Any) -> StateFork:
        fork = fork_simstate(*args, **kwargs)
        target.write_bytes(b"x" * size)
        return fork

    code = "parent_mismatch" if member == "parent.simstate" else "child_mismatch"
    with (
        patch("simbox.deploy.expense_fork.fork_simstate", tamper),
        pytest.raises(MeshOperationError, match=code),
    ):
        create_expense_fork(tmp_path, seed, approval)


def test_late_root_addition_during_publication(tmp_path: Path) -> None:
    seed = produce(SimboxPaths(home=tmp_path))
    approval = ExpenseApproval(BUILD, digest(seed))
    extra = tmp_path / "expenses" / "unexpected"

    def add_entry(data: bytes) -> str:
        # The first root listing precedes hashing the parent.
        if data == seed:
            extra.write_bytes(b"unowned")
        return digest(data)

    with (
        patch("simbox.deploy.expense_fork.digest", add_entry),
        pytest.raises(MeshOperationError, match="unexpected_fork_entry"),
    ):
        create_expense_fork(tmp_path, seed, approval)
    assert extra.read_bytes() == b"unowned"
