"""Local leased runner for pinned, prebuilt synthetic regression probes."""

from __future__ import annotations

import logging
import math
import subprocess
import time
from collections.abc import Callable, Mapping
from hashlib import sha256
from uuid import uuid4

from simbox.core.fs import read_bounded_regular_bytes
from simbox.errors import FabricError
from simbox.fabric.artifacts import ArtifactStore
from simbox.fabric.interop import SimlockLease, acquire_simlock_lease, release_simlock_lease
from simbox.fabric.mesh_protocol import validate_mesh_timeout
from simbox.fabric.regression import Observation, Probe

_MAX_BUILD_BYTES = 1024 * 1024


def leased_runner(
    store: ArtifactStore,
    worker: str,
    artifacts: Mapping[str, str],
    execute: Callable[[SimlockLease, Probe, bytes, float], Observation],
    *,
    timeout_seconds: float = 30,
) -> Callable[[Probe], Observation]:
    """Create a single-search runner for bisect_regression.

    Supply trusted revision -> CAS ID pins independently of the history's raw
    build hashes. Only small file builds are supported. The trusted synchronous
    callback must restore and attest both input pins on every attempt, honor
    the absolute monotonic deadline and reap any subprocess before returning.
    Local filesystem calls are cooperative. Cleanup has a separate 1s lock budget.
    """
    budget = validate_mesh_timeout(timeout_seconds)
    pins = dict(artifacts)
    deadline = time.monotonic() + budget

    def run(probe: Probe) -> Observation:
        unavailable = Observation(probe, "unavailable")
        artifact = pins.get(probe.revision)
        remaining = deadline - time.monotonic()
        # Simlock requires at least one second. Never round up the work budget.
        if artifact is None or remaining < 1:
            return unavailable
        try:
            lease = acquire_simlock_lease(
                store.paths,
                worker,
                owner=uuid4().hex,
                prefer_builtin=True,
                timeout_seconds=remaining,
                ttl_seconds=math.ceil(budget) + 5,
            )
        except (FabricError, OSError):
            return unavailable
        try:
            if time.monotonic() >= deadline:
                return unavailable
            data = read_bounded_regular_bytes(
                store.payload_path(artifact), _MAX_BUILD_BYTES, follow_symlinks=False
            )
            if sha256(data).hexdigest() != probe.build_sha256:
                return unavailable
            manifest = store.verified_manifest(artifact)
            if (
                manifest.kind != "file"
                or manifest.root_type != "file"
                or len(manifest.entries) != 1
                or manifest.entries[0].sha256 != probe.build_sha256
                or time.monotonic() >= deadline
            ):
                return unavailable
            observed = execute(lease, probe, data, deadline)
        except (FabricError, OSError, subprocess.SubprocessError):
            return unavailable
        finally:
            try:
                released = release_simlock_lease(
                    store.paths,
                    lease.resource,
                    lease_id=lease.lease_id,
                    owner=lease.owner,
                    prefer_builtin=True,
                    timeout_seconds=1,
                )["released"]
            except (FabricError, OSError):
                released = False
            if not released:
                logging.getLogger(__name__).warning(
                    "Could not confirm regression lease release for revision %s", probe.revision
                )
        if not released or time.monotonic() >= deadline:
            # A discarded verdict must not conceal a change in attested inputs.
            return Observation(observed.inputs, "unavailable")
        return observed

    return run
