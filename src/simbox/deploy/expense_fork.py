"""Fixed file effects under the mesh worker's exclusive operation lock."""

from __future__ import annotations

import io
import json
import os
import stat
import tarfile
from pathlib import Path
from typing import Any

from simbox.core.fs import fsync_dir_strict, read_bounded_regular_bytes, try_rename_noreplace
from simbox.fabric.expense_handoff import PACKAGE, ExpenseApproval, verified_expenses
from simbox.fabric.handoff import digest, reject, validate_request
from simbox.fabric.simstate import SimstateFixture
from simbox.fabric.state_fork import fork_simstate
from simbox.paths import SimboxPaths

_DOCUMENTS: dict[str, dict[str, Any]] = {
    "expenses.json": {},
    "expenses.xml": {},
    "permission.json": {},
}
_TREE = {
    "parent.simstate": {},
    "state-forks": {
        "coffee": {"fork.json": {}, "state.json": {}, "files": {"Documents": _DOCUMENTS}}
    },
}


def _walk(
    fd: int,
    tree: dict[str, Any],
    records: dict[str, list[int]],
    *,
    publish: dict[str, str] | None = None,
    remove: bool = False,
    prefix: str = "",
) -> None:
    # Btrfs can hide new entries on a reused open directory description.
    # Reopen the pinned directory for each pass without resolving its path.
    listing = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    try:
        entries = set(os.listdir(listing))
    finally:
        os.close(listing)
    if entries != tree.keys():
        reject("unexpected_fork_entry")
    for name, children in tree.items():
        key = prefix + name
        before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not (stat.S_ISDIR(before.st_mode) if children else stat.S_ISREG(before.st_mode)):
            reject("unsafe_fork")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
        child = os.open(name, flags | (os.O_DIRECTORY if children else 0), dir_fd=fd)
        try:
            info = os.fstat(child)
            if (
                not os.path.samestat(before, info)
                or info.st_uid != os.geteuid()
                or (not children and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
            ):
                reject("unsafe_fork")
            if publish is not None and key in publish:
                parent = key == "parent.simstate"
                limit = 16384 if parent else 4096
                if info.st_size > limit:
                    reject("parent_mismatch" if parent else "child_mismatch")
                with os.fdopen(child, "rb", closefd=False) as stream:
                    data = stream.read(limit + 1)
                if len(data) != info.st_size or digest(data) != publish[key]:
                    reject("parent_mismatch" if parent else "child_mismatch")
            identity = [info.st_dev, info.st_ino]
            if remove:
                if records.get(key) != identity:
                    reject("fork_replaced")
            else:
                records[key] = identity
            if children:
                _walk(child, children, records, publish=publish, remove=remove, prefix=key + "/")
            if publish is not None:
                os.fchmod(
                    child, 0o700 if children else (0o400 if name == "parent.simstate" else 0o600)
                )
                os.fsync(child)
            if not os.path.samestat(info, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                reject("fork_replaced")
            if remove:
                if children:
                    os.rmdir(name, dir_fd=fd)
                else:
                    os.unlink(name, dir_fd=fd)
        finally:
            os.close(child)
    os.fsync(fd)


def create_expense_fork(
    workspace: Path, seed: bytes, approval: ExpenseApproval
) -> dict[str, list[int]]:
    slot = workspace / "expenses"
    slot.mkdir(mode=0o700)
    fsync_dir_strict(workspace)
    paths = SimboxPaths(home=slot)
    parent = slot / "parent.simstate"
    with verified_expenses(
        paths, seed, expected=approval.identity, expected_sha256=approval.archive_sha256
    ) as staged:
        # The seed now matches the local reconstruction byte for byte. Read
        # its manifest directly so a replaced path cannot supply the pins.
        with tarfile.open(fileobj=io.BytesIO(seed), mode="r:gz") as archive:
            manifest = archive.extractfile("state.json")
            if manifest is None:
                reject("parent_mismatch")
            with manifest:
                fixture = SimstateFixture.from_dict(json.load(manifest))
        if try_rename_noreplace(staged, parent) is not True:
            reject("parent_unavailable")
    fsync_dir_strict(slot)
    fork = fork_simstate(
        paths,
        parent,
        name="coffee",
        parent_sha256=approval.archive_sha256,
        expected_bundle_id=PACKAGE,
        expected_platform="android",
    )
    if fixture.state_id != fork.parent_state_id:
        reject("parent_mismatch")
    expected = {"parent.simstate": approval.archive_sha256}
    for name in _DOCUMENTS:
        member = "files/Documents/" + name
        expected["state-forks/coffee/" + member] = fixture.member_hashes[member]
    fd = os.open(slot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        records = {"": [info.st_dev, info.st_ino]}
        if info.st_uid != os.geteuid():
            reject("unsafe_fork")
        _walk(fd, _TREE, records, publish=expected)
        # Recheck even the earliest entries after publication. This still
        # requires same-UID consumers to respect the operation lock.
        current = {"": records[""]}
        _walk(fd, _TREE, current)
        if current != records or not os.path.samestat(info, slot.lstat()):
            reject("fork_replaced")
        return records
    finally:
        os.close(fd)


def cleanup_expense_fork(workspace: Path, lock: int, request: dict[str, Any]) -> None:
    try:
        saved = json.loads(read_bounded_regular_bytes(workspace / "fork.json", 8192))
    except FileNotFoundError:
        reject("unknown_fork")
    if (
        not isinstance(saved, dict)
        or validate_request(saved.get("request")) != request
        or saved.get("phase") != "fork"
        or saved.get("result") != "completed"
        or not isinstance(saved.get("owned"), dict)
    ):
        reject("unknown_fork")
    fd = os.open("expenses", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=lock)
    try:
        info = os.fstat(fd)
        current = {"": [info.st_dev, info.st_ino]}
        if current[""] != saved["owned"].get(""):
            reject("fork_replaced")
        _walk(fd, _TREE, current)
        if current != saved["owned"]:
            reject("fork_replaced")
        _walk(fd, _TREE, current, remove=True)
        if not os.path.samestat(info, os.stat("expenses", dir_fd=lock, follow_symlinks=False)):
            reject("fork_replaced")
        os.rmdir("expenses", dir_fd=lock)
        os.fsync(lock)
    finally:
        os.close(fd)
