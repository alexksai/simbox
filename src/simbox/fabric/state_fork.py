"""Local, writable copies of digest-pinned app-container fixtures."""

from __future__ import annotations

import hashlib
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from simbox.core.fs import (
    atomic_write_json,
    ensure_free_disk_space,
    fsync_dir,
    read_bounded_regular_bytes,
    try_rename_noreplace,
)
from simbox.core.validate import validate_safe_segment
from simbox.errors import FabricError
from simbox.fabric.protocol import validate_driver_path
from simbox.fabric.simstate import (
    MAX_SIMSTATE_UNCOMPRESSED_BYTES,
    MAX_SIMSTATE_WIRE_BYTES,
    extract_simstate,
)
from simbox.paths import SimboxPaths


@dataclass(frozen=True)
class StateFork:
    workspace: Path
    parent_state_id: str
    parent_sha256: str
    restore_method: str = "simstate-extract"

    def to_dict(self) -> dict[str, str]:
        return {
            "workspace": str(self.workspace),
            "parent_state_id": self.parent_state_id,
            "parent_sha256": self.parent_sha256,
            "restore_method": self.restore_method,
        }


def fork_simstate(
    paths: SimboxPaths, state_file: Path | str, *, name: str, parent_sha256: str
) -> StateFork:
    """Publish a private writable fixture under SIMBOX_HOME/state-forks/name."""
    validate_safe_segment(name, label="fork name", error_cls=FabricError)
    if not isinstance(parent_sha256, str) or not re.fullmatch("[0-9a-f]{64}", parent_sha256):
        raise FabricError("parent_sha256 must be a lowercase SHA-256 digest")
    source = validate_driver_path(state_file, "state_file")
    root = paths.home / "state-forks"
    target = root / name
    try:
        data = read_bounded_regular_bytes(source, MAX_SIMSTATE_WIRE_BYTES)
        if hashlib.sha256(data).hexdigest() != parent_sha256:
            raise FabricError("Parent .simstate SHA-256 mismatch")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink():
            raise FabricError("Refusing symlinked state-forks directory")
        ensure_free_disk_space(root, len(data) + MAX_SIMSTATE_UNCOMPRESSED_BYTES)
        with tempfile.TemporaryDirectory(dir=root, prefix=".fork-") as tmp:
            # Extract exactly the bytes we hashed, even if the source changes.
            snapshot = Path(tmp) / "parent.simstate"
            snapshot.write_bytes(data)
            child = Path(tmp) / "child"
            fixture = extract_simstate(snapshot, child)
            result = StateFork(target, fixture.state_id, parent_sha256)
            atomic_write_json(child / "fork.json", result.to_dict(), mode=0o600)
            fsync_dir(child)
            published = try_rename_noreplace(child, target)
            if published is None:
                raise FabricError("Filesystem lacks atomic no-replace rename for state forks")
            if not published:
                raise FabricError(f"State fork already exists: {target}")
            fsync_dir(root)
            return result
    except OSError as exc:
        raise FabricError(f"Cannot fork .simstate into {target}: {exc}") from exc
