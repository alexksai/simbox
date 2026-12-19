"""Exercise the fixed expenses checkpoint across real outbound worker processes."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from test_expense_transfer import BUILD, write
from test_expense_transfer import homes as homes

import simbox
from simbox.deploy import DeployConfig, HostCapabilityReport, create_deploy_server
from simbox.deploy.mesh_worker import mesh_exchange
from simbox.deploy.private_handoff import exchange, serve_private_handoff
from simbox.errors import HostCheckError
from simbox.examples.expenses.mesh import approve_checkpoint
from simbox.examples.expenses.transfer import local_approval
from simbox.fabric.expense_handoff import ExpenseApproval
from simbox.fabric.handoff import digest, request_digest, validate_request
from simbox.fabric.mesh_protocol import MESH_PROTOCOL_VERSION, MeshOperationError
from simbox.fabric.models import BackendKind, HardwareProvenance, NodeCapabilityManifest, NodeStatus
from simbox.paths import SimboxPaths


@pytest.mark.parametrize(("collision", "interrupt"), [(False, False), (True, False), (False, True)])
def test_expense_loopback(
    homes: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    collision: bool,
    interrupt: bool,
) -> None:
    source, home = homes
    monkeypatch.chdir(source)
    installed = "site-packages" in Path(simbox.__file__).parts

    def invoke(module: str, *args: str, cwd: Path = home) -> subprocess.CompletedProcess[bytes]:
        proc = subprocess.run(
            [sys.executable, "-I" if installed else "-P", "-m", "simbox.examples." + module, *args],
            cwd=cwd,
            env=dict(os.environ, LC_ALL="C", PYTHONPATH=str(Path(simbox.__file__).parents[1])),
            capture_output=True,
            timeout=20,
        )
        assert not proc.stderr
        return proc

    produced = invoke("expenses.transfer", "produce", cwd=source)
    assert produced.returncode == 0
    seed = (source / "coffee.simstate").read_bytes()
    for directory in (home, source):
        write(directory / "approved.sha256", digest(seed) + "\n")
    control = tmp_path / "broker"
    control.mkdir()
    caps = HostCapabilityReport(
        "linux-vm",
        "x86_64",
        False,
        "synthetic",
        False,
        False,
        False,
        "cpu",
        "cpu",
        8192,
        6144,
        64.0,
        str(control),
        "native",
        "synthetic",
        (),
    )
    with patch("simbox.deploy.onboarding.probe_host_capabilities", return_value=caps):
        server, _, _ = create_deploy_server(
            SimboxPaths(home=control),
            DeployConfig(host="127.0.0.1", port=0, auto_token=True, auto_install_engine=False),
        )
    with server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            broker = server.mesh
            assert broker
            origin = f"http://127.0.0.1:{server.server_port}"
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
            # Lose the response after the real server commits, then retry in this process.
            lost = subprocess.run(
                [
                    sys.executable,
                    "-P",
                    "-c",
                    """
import json, os, sys
from unittest.mock import patch
from simbox.examples.expenses.mesh import approve_checkpoint, mesh_exchange
from simbox.fabric.handoff import digest

def drop(*args):
    result = mesh_exchange(*args)
    proof = [digest(result["session_id"].encode()), result["lease_generation"]]
    print(json.dumps(proof), flush=True)
    os._exit(42)

with patch("simbox.examples.expenses.mesh.mesh_exchange", drop):
    approve_checkpoint(None, *json.load(sys.stdin))
""",
                ],
                input=json.dumps([origin, node, key]).encode(),
                env=dict(os.environ, LC_ALL="C", PYTHONPATH=str(Path(simbox.__file__).parents[1])),
                capture_output=True,
                timeout=20,
            )
            assert lost.returncode == 42 and not lost.stderr
            attempt = source / "establish.attempt"
            pending = attempt.read_bytes()
            assert key.encode() not in pending
            assert attempt.stat().st_mode & 0o7777 == 0o600
            with patch("simbox.examples.expenses.mesh.mesh_exchange") as send:
                for target, name, token in (
                    (origin, node, "a" * 32),
                    (origin, "different", key),
                    ("http://127.0.0.1:1", node, key),
                ):
                    with pytest.raises(MeshOperationError, match="invalid_attempt"):
                        approve_checkpoint(broker, target, name, token)
                assert attempt.read_bytes() == pending
                attempt.chmod(0o644)
                with pytest.raises(MeshOperationError):
                    approve_checkpoint(broker, origin, node, key)
                attempt.chmod(0o600)
                for bad in (b"0" * 96, b"x" * 4097, b""):
                    attempt.write_bytes(bad)
                    with pytest.raises(MeshOperationError):
                        approve_checkpoint(broker, origin, node, key)
                attempt.unlink()
                attempt.symlink_to("approved.sha256")
                with pytest.raises(OSError, match="establish") as unsafe:
                    approve_checkpoint(broker, origin, node, key)
                assert unsafe.value.errno == errno.ELOOP
                attempt.unlink()
                write(attempt, pending.decode())
                send.assert_not_called()

            def competing_call(*args: Any) -> dict[str, Any]:
                with pytest.raises(MeshOperationError, match="producer_busy"):
                    approve_checkpoint(broker, origin, node, key)
                return mesh_exchange(*args)

            with patch("simbox.examples.expenses.mesh.mesh_exchange", competing_call):
                if interrupt:
                    with patch.object(
                        broker, "approve_expense_handoff", side_effect=TimeoutError
                    ) as issue:
                        with pytest.raises(TimeoutError):
                            approve_checkpoint(broker, origin, node, key)
                        with pytest.raises(MeshOperationError, match="invalid_attempt"):
                            approve_checkpoint(broker, origin, node, key)
                        issue.assert_called_once()
                    return
                grant, data = approve_checkpoint(broker, origin, node, key)
            with patch.object(broker, "approve_expense_handoff") as duplicate:
                with pytest.raises(MeshOperationError, match="invalid_attempt"):
                    approve_checkpoint(broker, origin, node, key)
                duplicate.assert_not_called()
            session = json.loads(data)["session"]
            assert json.loads(lost.stdout) == [
                digest(session["session_id"].encode()),
                session["lease_generation"],
            ]
            req = grant.request
            assert req["version"] == 2
            assert len(data) <= 8192
            write(home / "worker.json", data.decode())
            args = (origin, req["op_id"], req["request_digest"], digest(data))

            def worker(*, opt_in: bool = True) -> dict[str, Any]:
                proc = invoke("handoff_worker", *(["--expenses"] if opt_in else []), *args)
                result = json.loads(proc.stdout)
                assert (proc.returncode == 0) == result["ok"]
                return result

            for extra in (
                dict(version=True),
                dict(version=1),
                dict(version=2.0),
                dict(descriptor={}),
                dict(source_rev="f" * 40),
                dict(command="bad"),
            ):
                invalid = dict(req, **extra)
                del invalid["request_digest"]
                with pytest.raises(MeshOperationError):
                    validate_request(dict(invalid, request_digest=request_digest(invalid)))
            with pytest.raises(MeshOperationError):
                broker.approve_handoff(node, "demo", "counter", "a" * 40, seed, ttl=60)
            with pytest.raises(MeshOperationError):
                broker.approve_expense_handoff(
                    node, "demo", "coffee", seed + b"x", approval=local_approval(), ttl=60
                )
            with pytest.raises(MeshOperationError):
                broker.approve_expense_handoff(
                    node,
                    "demo",
                    "coffee",
                    seed + b"x",
                    approval=ExpenseApproval(local_approval().identity, digest(seed + b"x")),
                    ttl=60,
                )
            with pytest.raises(HostCheckError):
                server.enable_browser_handoff(source / "panel", req)
            with pytest.raises(MeshOperationError):
                broker.handoff(req, grant.view, "fork")
            endpoint = Path(os.environ["XDG_RUNTIME_DIR"]) / "local.sock"
            with serve_private_handoff(endpoint, broker, req):
                assert not exchange(endpoint, "fork", req["op_id"], grant.fork)["ok"]
                assert (
                    exchange(endpoint, "dry_run", req["op_id"], grant.fork, expenses=True)[
                        "result"
                    ]["state"]
                    == "approved"
                )
                assert exchange(endpoint, "fork", req["op_id"], grant.fork, expenses=True)["ok"]
            with pytest.raises(MeshOperationError):
                broker.poll(
                    key,
                    dict(
                        json.loads(data)["session"],
                        action="handoff",
                        request=req,
                        credential=grant.worker,
                    ),
                )
            assert worker(opt_in=False)["error"] == "invalid_input"
            write(home / "approved.sha256", "0" * 64)
            assert worker()["error"] == "invalid_input"
            write(home / "approved.sha256", digest(seed))
            write(home / "inventory.json", json.dumps(dict(BUILD, sdk=36)))
            assert worker()["error"] == "invalid_input"
            write(home / "inventory.json", json.dumps(BUILD))
            assert not (home / "mesh").exists()
            assert broker.inspect_handoff(req)["state"] == "queued"
            snapshot = broker.mesh_dir / (req["op_id"] + ".json")
            approved = snapshot.read_bytes()
            assert len(approved) <= 65536
            snapshot.write_text(json.dumps(dict(json.loads(approved), seed="AAAA")))
            assert worker()["error"] == "poll_unconfirmed"
            assert broker.inspect_handoff(req)["state"] == "queued"
            snapshot.write_bytes(approved)
            poll = broker.poll

            def interrupt(token: str, payload: dict[str, Any]) -> dict[str, Any] | None:
                return None if "result" in payload else poll(token, payload)

            with monkeypatch.context() as scoped:
                scoped.setattr(broker, "poll", interrupt)
                assert worker()["error"] == "poll_unconfirmed"
            assert broker.inspect_handoff(req)["state"] == "dispatched"
            slot = home / "mesh/handoffs/expenses/coffee" / req["op_id"] / "expenses"
            parent = slot / "parent.simstate"
            docs = slot / "state-forks/coffee/files/Documents"
            assert parent.read_bytes() == seed and parent.stat().st_mode & 0o777 == 0o400
            assert (docs / "expenses.json").read_bytes() == (source / "expenses.json").read_bytes()
            assert (docs / "permission.json").read_bytes() == (
                source / "permission.json"
            ).read_bytes()
            xml = docs / "expenses.xml"
            assert b"lunch" in xml.read_bytes()
            xml.write_bytes(b"private change")
            for _ in range(2):
                assert worker()["result"] == "completed"
                assert xml.read_bytes() == b"private change" and parent.read_bytes() == seed
            broker.handoff(req, grant.control, "cleanup")
            if collision:
                (docs / "unexpected").symlink_to(source / "expenses.xml")
                assert worker()["error"] == "uncertain"
                assert xml.exists() and parent.exists() and (source / "expenses.xml").exists()
            else:
                with monkeypatch.context() as scoped:
                    scoped.setattr(broker, "poll", interrupt)
                    assert worker()["error"] == "poll_unconfirmed"
                assert not slot.exists()
                assert worker()["phase"] == "cleanup"
                assert worker()["phase"] == "cleanup"
            assert (slot.parent / "fork.json").exists() and (slot.parent / "cleanup.json").exists()
            broker.handoff(req, grant.control, "revoke")
            assert worker()["error"] == "poll_unconfirmed"
        finally:
            server.shutdown()
            thread.join(5)
