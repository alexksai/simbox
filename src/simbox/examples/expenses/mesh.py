"""Local operator API for a dedicated, already paired worker."""

from __future__ import annotations

import json
import secrets

from simbox.deploy.mesh import MeshBroker
from simbox.deploy.mesh_worker import mesh_exchange
from simbox.examples.expenses.transfer import approved_checkpoint
from simbox.fabric.handoff import HandoffGrant, reject
from simbox.fabric.mesh_protocol import MESH_PROTOCOL_VERSION, normalize_console_origin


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
    approval, seed = approved_checkpoint()
    session = dict(protocol_version=MESH_PROTOCOL_VERSION, session_id=secrets.token_hex(16))
    established = mesh_exchange(origin, "poll", key, dict(session, action="establish"))
    if established.get("node_id") != node_id:
        reject("node_mismatch")
    session["lease_generation"] = established["lease_generation"]
    grant = broker.approve_expense_handoff(
        node_id, "expenses", "coffee", seed, approval=approval, ttl=ttl
    )
    if session["lease_generation"] != grant.request["lease_generation"]:
        broker.handoff(grant.request, grant.control, "revoke")
        reject("invalid_session")
    bundle = json.dumps(
        dict(origin=origin, key=key, session=session, request=grant.request, worker=grant.worker)
    ).encode()
    return grant, bundle
