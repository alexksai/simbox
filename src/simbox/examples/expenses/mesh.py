"""Local operator API for a dedicated, already paired worker."""

from __future__ import annotations

import fcntl
import hmac
import json
import os
import re
import secrets
import stat
from pathlib import Path

from simbox.core.fs import atomic_write_bytes
from simbox.deploy.mesh import MeshBroker
from simbox.deploy.mesh_worker import mesh_exchange
from simbox.examples.expenses.transfer import approved_checkpoint
from simbox.fabric.handoff import HandoffGrant, digest, reject
from simbox.fabric.mesh_protocol import (
    MESH_PROTOCOL_VERSION,
    normalize_console_origin,
    validate_lease_generation,
    validate_worker_token,
)
from simbox.fabric.models import validate_fabric_slug


def _pending_id(directory: int, path: Path, key: str, pins: bytes) -> str:
    """Authenticate a fixed-width attempt without storing the pairing credential."""

    def record(identifier: bytes) -> bytes:
        return identifier + hmac.digest(key.encode(), identifier + pins, "sha256").hex().encode()

    try:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=directory
        )
    except FileNotFoundError:
        identifier = secrets.token_hex(16).encode()
        atomic_write_bytes(path, record(identifier), mode=0o600)
    else:
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
                or info.st_size != 96
            ):
                reject("invalid_attempt")
            data = os.read(fd, 97)
        finally:
            os.close(fd)
        identifier = data[:32]
        if not re.fullmatch(rb"[0-9a-f]{32}", identifier) or not hmac.compare_digest(
            data, record(identifier)
        ):
            reject("invalid_attempt")
    # Also retry the durability barrier after an earlier failed directory sync.
    os.fsync(directory)
    return identifier.decode("ascii")


def approve_checkpoint(
    broker: MeshBroker,
    origin: str,
    node_id: str,
    key: str,
    *,
    ttl: int = 600,
    approved_https_origin: str | None = None,
) -> tuple[HandoffGrant, bytes]:
    """Read fixed private inputs, establish one session and return a sensitive worker bundle."""
    if normalize_console_origin(origin) != origin:
        reject("invalid_origin")
    if approved_https_origin is None:
        if not origin.startswith("http://127.0.0.1:"):
            reject("invalid_origin")
    elif not origin.startswith("https://") or origin != approved_https_origin:
        reject("invalid_origin")
    validate_worker_token(key)
    validate_fabric_slug(node_id, "node_id")
    if type(ttl) is not int or not 1 <= ttl <= 3600:
        reject("invalid_ttl")
    directory = os.open(".", os.O_DIRECTORY | os.O_RDONLY)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            reject("producer_busy")
        approval, seed = approved_checkpoint()
        path = Path(f"/proc/self/fd/{directory}/establish.attempt")
        pins = json.dumps([origin, node_id, digest(seed), ttl]).encode()
        identifier = _pending_id(directory, path, key, pins)
        session = dict(protocol_version=MESH_PROTOCOL_VERSION, session_id=identifier)
        established = mesh_exchange(origin, "poll", key, dict(session, action="establish"))
        if established.get("node_id") != node_id:
            reject("node_mismatch")
        if (
            established.get("action") != "establish"
            or established.get("session_id") != identifier
            or established.get("ok") is not True
        ):
            reject("invalid_session")
        session["lease_generation"] = validate_lease_generation(established.get("lease_generation"))
        # A grant may commit even if its caller never receives the bundle.
        atomic_write_bytes(path, b"consumed\n", mode=0o600)
        os.fsync(directory)
        grant = broker.approve_expense_handoff(
            node_id, "expenses", "coffee", seed, approval=approval, ttl=ttl
        )
    finally:
        os.close(directory)
    if session["lease_generation"] != grant.request["lease_generation"]:
        broker.handoff(grant.request, grant.control, "revoke")
        reject("invalid_session")
    bundle = json.dumps(
        dict(origin=origin, key=key, session=session, request=grant.request, worker=grant.worker)
    ).encode()
    return grant, bundle
