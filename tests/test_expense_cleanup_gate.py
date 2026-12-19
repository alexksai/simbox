"""Remote expense cleanup requires broker-confirmed fork completion."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from test_expense_handoff import BUILD, digest, produce

from simbox.deploy.mesh import MeshBroker
from simbox.deploy.mesh_worker import run_handoff_once
from simbox.fabric.expense_handoff import ExpenseApproval
from simbox.fabric.handoff import synthetic_seed
from simbox.fabric.mesh_protocol import MESH_PROTOCOL_VERSION, MeshOperationError
from simbox.fabric.models import BackendKind, HardwareProvenance, NodeCapabilityManifest, NodeStatus
from simbox.paths import SimboxPaths


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("state", ["cancelled", "failed", "uncertain", "completed"])
def test_cleanup_gate(tmp_path: Path, version: int, state: str) -> None:
    node = "demo-linux"
    manifest = NodeCapabilityManifest(
        node,
        BackendKind.LINUX_X86SIM,
        HardwareProvenance.LINUX_EMULATED,
        NodeStatus.READY,
        "linux",
        "x86_64",
        1,
        1.0,
    )
    with closing(MeshBroker(tmp_path)) as broker:
        pair = broker.pair(
            broker.issue_join_code(node_id=node)["code"],
            dict(protocol_version=MESH_PROTOCOL_VERSION, manifest=manifest.to_dict()),
        )
        assert pair
        key = pair["key"]
        session = dict(protocol_version=MESH_PROTOCOL_VERSION, session_id="session-expenses")
        active = broker.poll(key, dict(session, action="establish"))
        assert active
        session["lease_generation"] = active["lease_generation"]
        if version == 2:
            seed = produce(SimboxPaths(home=tmp_path))
            approval = ExpenseApproval(BUILD, digest(seed))
            grant = broker.approve_expense_handoff(
                node, "expenses", "coffee", seed, approval=approval, ttl=60
            )
        else:
            grant = broker.approve_handoff(
                node, "demo", "counter", "a" * 40, synthetic_seed(tmp_path), ttl=60
            )
        req = grant.request
        poll = dict(session, action="handoff", credential=grant.worker, request=req)
        if version == 2:
            poll["expense_profile"] = req["descriptor"]["profile"]
        broker.handoff(req, grant.fork, "fork")
        with pytest.raises(MeshOperationError, match="still_active"):
            broker.handoff(req, grant.control, "cleanup")
        if state == "cancelled":
            broker.handoff(req, grant.control, "cancel")
        elif version == 2 and state == "uncertain":
            worker = tmp_path / "worker"
            worker.mkdir(mode=0o700)

            def exchange(
                origin: str, endpoint: str, token: str, payload: dict[str, Any]
            ) -> dict[str, Any]:
                if "result" in payload:
                    assert payload["result"] == "completed"
                    raise TimeoutError
                reply = broker.poll(token, payload)
                assert reply
                return reply

            with (
                patch("simbox.deploy.mesh_worker.mesh_exchange", exchange),
                pytest.raises(TimeoutError),
            ):
                run_handoff_once(worker, "local", key, session, req, grant.worker, expense=approval)
            broker.handoff(req, grant.control, "cancel")
        else:
            job = broker.poll(key, poll)
            assert job and job["phase"] == "fork"
            broker.poll(key, dict(poll, phase="fork", result=state))

        before = broker.inspect_handoff(req)
        assert before["state"] == state
        if version == 2 and state != "completed":
            with pytest.raises(MeshOperationError, match="permission_denied"):
                broker.handoff(req, grant.control, "cleanup")
            assert broker.inspect_handoff(req) == before
            idle = broker.poll(key, poll)
            assert idle and idle["phase"] is None
        else:
            queued = broker.handoff(req, grant.control, "cleanup")
            assert queued["cleanup"] == "queued"
            assert broker.handoff(req, grant.control, "cleanup") == queued
            job = broker.poll(key, poll)
            assert job and job["phase"] == "cleanup"
