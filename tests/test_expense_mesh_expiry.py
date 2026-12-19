"""Expiry during worker polling and private expense staging."""

from __future__ import annotations

import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from test_expense_transfer import homes as homes
from test_expense_transfer import run, write

from simbox.deploy.handoff import Handoff
from simbox.deploy.mesh import MeshBroker
from simbox.errors import FabricError
from simbox.examples.expenses.transfer import approved_checkpoint
from simbox.fabric.expense_handoff import ExpenseApproval
from simbox.fabric.handoff import digest
from simbox.fabric.mesh_protocol import MESH_PROTOCOL_VERSION, MeshOperationError
from simbox.fabric.models import BackendKind, HardwareProvenance, NodeCapabilityManifest, NodeStatus


def checkpoint(source: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ExpenseApproval, bytes]:
    monkeypatch.chdir(source)
    assert run(source, "produce").returncode == 0
    write(source / "approved.sha256", digest((source / "coffee.simstate").read_bytes()))
    return approved_checkpoint()


@pytest.mark.parametrize(
    ("boundary", "retry", "preflight", "expected"),
    [
        ("verify", False, True, "cancelled"),
        ("verify", False, False, "cancelled"),
        ("verify", True, True, "uncertain"),
        ("verify", True, False, "uncertain"),
        ("save", False, False, "uncertain"),
    ],
)
def test_expiry_during_poll(
    homes: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
    retry: bool,
    preflight: bool,
    expected: str,
) -> None:
    source, home = homes
    approval, seed = checkpoint(source, monkeypatch)
    with closing(MeshBroker(home)) as broker, patch("simbox.deploy.handoff.time") as clock:
        clock.time.return_value = 1_900_000_000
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
        pair = broker.pair(
            broker.issue_join_code(node_id=node)["code"],
            dict(protocol_version=MESH_PROTOCOL_VERSION, manifest=manifest.to_dict()),
        )
        assert pair
        key = pair["key"]
        session = dict(protocol_version=MESH_PROTOCOL_VERSION, session_id="session-expenses")
        active = broker.poll(key, dict(session, action="establish"))
        assert active
        grant = broker.approve_expense_handoff(
            node, "expenses", "coffee", seed, approval=approval, ttl=60
        )
        req = grant.request
        broker.handoff(req, grant.fork, "fork")
        payload = dict(
            session,
            action="handoff",
            lease_generation=active["lease_generation"],
            credential=grant.worker,
            request=req,
            expense_profile=req["descriptor"]["profile"],
        )
        if retry:
            first = broker.poll(key, payload)
            assert first and first["seed"] and not first["retry"]
        if preflight:
            payload["preflight"] = True

        verify = ExpenseApproval.verify
        save = Handoff.save

        def verify_then_expire(self: ExpenseApproval, root: Path, archive: bytes) -> None:
            verify(self, root, archive)
            clock.time.return_value = req["expires_at"]

        def save_then_expire(self: Handoff) -> None:
            save(self)
            if self.data["state"] == "dispatched":
                clock.time.return_value = req["expires_at"]

        if boundary == "verify":
            monkeypatch.setattr(ExpenseApproval, "verify", verify_then_expire)
        else:
            monkeypatch.setattr(Handoff, "save", save_then_expire)
        with pytest.raises(MeshOperationError) as error:
            broker.poll(key, payload)
        assert error.value.code == "grant_revoked"
        saved = Handoff.load(broker.mesh_dir, req).data
        assert saved["revoked"] and saved["seed"] == ""
        assert saved["state"] == expected
        assert [event["state"] for event in saved["events"]] == (
            ["queued", "cancelled"]
            if expected == "cancelled"
            else ["queued", "dispatched", "uncertain"]
        )
        clock.time.return_value = req["expires_at"] - 1
        with pytest.raises(MeshOperationError) as again:
            broker.poll(key, payload)
        assert again.value.code == "grant_revoked"


@pytest.mark.parametrize(
    ("effective_owner", "mode", "allowed"),
    [
        (True, 0o700, True),
        (False, 0o700, False),
        (True, 0o750, False),
        (True, 0o1700, False),
    ],
)
def test_staging_owner_and_mode(
    homes: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    effective_owner: bool,
    mode: int,
    allowed: bool,
) -> None:
    source, home = homes
    approval, seed = checkpoint(source, monkeypatch)
    home.chmod(mode)
    owner = home.stat().st_uid
    monkeypatch.setattr(os, "geteuid", lambda: owner if effective_owner else owner + 1)
    monkeypatch.setattr(os, "getuid", lambda: owner + 1 if effective_owner else owner)
    if allowed:
        approval.verify(home, seed)
    else:
        with pytest.raises(FabricError, match="private expenses home"):
            approval.verify(home, seed)
    assert not list(home.glob(".expenses-*"))
