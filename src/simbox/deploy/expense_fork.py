"""Fixed file effects under the mesh worker's exclusive operation lock."""

from __future__ import annotations

import io
import json
import os
import stat
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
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


_REFS = "expense-links"
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _entries(fd: int) -> set[str]:
    # Btrfs can hide new entries on a reused open directory description.
    # Reopen the pinned directory for each pass without resolving its path.
    listing = os.open(".", _DIRECTORY, dir_fd=fd)
    try:
        return set(os.listdir(listing))
    finally:
        os.close(listing)


@contextmanager
def _directory(parent: int, name: str) -> Iterator[int]:
    fd = os.open(name, _DIRECTORY, dir_fd=parent)
    try:
        yield fd
        if not os.path.samestat(os.fstat(fd), os.stat(name, dir_fd=parent, follow_symlinks=False)):
            reject("fork_replaced")
    finally:
        os.close(fd)


def _roots(fd: int, refs: int) -> dict[str, list[int]]:
    records = {}
    for name, descriptor in (("", fd), (_REFS, refs)):
        info = os.fstat(descriptor)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            reject("unsafe_fork")
        records[name] = [info.st_dev, info.st_ino]
    return records


def _walk(
    fd: int,
    refs: int,
    tree: dict[str, Any],
    records: dict[str, list[int]],
    *,
    publish: dict[str, str] | None = None,
    remove: bool = False,
    prefix: str = "",
) -> None:
    if _entries(fd) != tree.keys():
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
                or (
                    not children
                    and (
                        not stat.S_ISREG(info.st_mode)
                        or (publish is not None and info.st_nlink != 1)
                    )
                )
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
                _walk(
                    child, refs, children, records, publish=publish, remove=remove, prefix=key + "/"
                )
            if publish is not None:
                os.fchmod(
                    child, 0o700 if children else (0o400 if name == "parent.simstate" else 0o600)
                )
                os.fsync(child)
            if not os.path.samestat(info, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                reject("fork_replaced")
            if not children:
                # The fixed tree has unique basenames. Keep each inode alive
                # between worker processes, even if its public name is removed.
                if publish is not None:
                    os.link(name, name, src_dir_fd=fd, dst_dir_fd=refs, follow_symlinks=False)
                    os.fsync(child)
                pin = os.stat(name, dir_fd=refs, follow_symlinks=False)
                if (
                    not stat.S_ISREG(pin.st_mode)
                    or pin.st_uid != os.geteuid()
                    or pin.st_nlink != 2
                    or (publish is None and info.st_nlink != 2)
                    or not os.path.samestat(info, pin)
                ):
                    reject("fork_replaced")
            if remove:
                if children:
                    os.rmdir(name, dir_fd=fd)
                else:
                    os.unlink(name, dir_fd=fd)
                    os.unlink(name, dir_fd=refs)
        finally:
            os.close(child)
    os.fsync(fd)
    if not prefix:
        expected = set() if remove else {"parent.simstate", "fork.json", "state.json", *_DOCUMENTS}
        if _entries(refs) != expected:
            reject("unexpected_fork_entry")
        os.fsync(refs)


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
    root = os.open(workspace, _DIRECTORY)
    try:
        os.mkdir(_REFS, mode=0o700, dir_fd=root)
        os.fsync(root)
        with _directory(root, "expenses") as fd, _directory(root, _REFS) as refs:
            records = _roots(fd, refs)
            _walk(fd, refs, _TREE, records, publish=expected)
            # Recheck even the earliest entries after publication.
            current = _roots(fd, refs)
            _walk(fd, refs, _TREE, current)
            if current != records:
                reject("fork_replaced")
        return records
    finally:
        os.close(root)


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
    if _REFS not in saved["owned"]:
        reject("unknown_fork")
    with _directory(lock, "expenses") as fd, _directory(lock, _REFS) as refs:
        current = _roots(fd, refs)
        _walk(fd, refs, _TREE, current)
        if current != saved["owned"]:
            reject("fork_replaced")
        _walk(fd, refs, _TREE, current, remove=True)
    os.rmdir("expenses", dir_fd=lock)
    os.rmdir(_REFS, dir_fd=lock)
    os.fsync(lock)
