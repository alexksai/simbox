"""Exercise the fixed expenses checkpoint across real outbound worker processes."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest
from test_expense_transfer import homes as homes
from test_expense_transfer import write

import simbox
from simbox.deploy import DeployConfig, HostCapabilityReport, create_deploy_server
from simbox.deploy.private_handoff import exchange, serve_private_handoff
from simbox.errors import FabricError
from simbox.examples.expenses.mesh import approve_checkpoint
from simbox.fabric.handoff import digest
from simbox.fabric.mesh_protocol import MESH_PROTOCOL_VERSION
from simbox.fabric.models import BackendKind, HardwareProvenance, NodeCapabilityManifest, NodeStatus
from simbox.paths import SimboxPaths

OPENSSL = shutil.which("openssl")


@pytest.mark.parametrize("wrong_host", [False, True])
def test_expense_tls(
    homes: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong_host: bool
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
    control.mkdir(mode=0o700)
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
            DeployConfig(
                host="127.0.0.1",
                port=0,
                auth_token=secrets.token_urlsafe(32),
                auto_install_engine=False,
            ),
        )
    with server, tempfile.TemporaryDirectory(dir=tmp_path) as directory:
        openssl = OPENSSL
        if not openssl:
            pytest.skip("OpenSSL CLI required for temporary TLS fixture")
        cert = Path(directory) / "cert.pem"
        private = Path(directory) / "key.pem"
        san = "DNS:wrong.invalid" if wrong_host else "IP:127.0.0.1"
        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=fixture",
                "-addext",
                f"subjectAltName={san}",
                "-keyout",
                str(private),
                "-out",
                str(cert),
            ],
            check=True,
            timeout=15,
            capture_output=True,
            env=dict(os.environ, LC_ALL="C"),
        )
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, private)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with ExitStack() as cleanup:
            broker = server.mesh
            if broker:
                cleanup.callback(broker.close)
            cleanup.callback(thread.join, 5)
            cleanup.callback(server.shutdown)
            cleanup.callback((home / "worker.json").unlink, missing_ok=True)
            assert broker
            origin = f"https://127.0.0.1:{server.server_port}"
            node = "demo-linux"
            cleanup.callback(broker.revoke_node, node)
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
            for target, pin in (
                (origin, None),
                (origin, origin + "/"),
                (origin + "/", origin + "/"),
                (origin.replace("https:", "http:"), origin),
                ("https://user@localhost", "https://user@localhost"),
                ("http://example.invalid:80", None),
            ):
                with patch("simbox.examples.expenses.mesh.mesh_exchange") as send:
                    with pytest.raises(FabricError):
                        approve_checkpoint(broker, target, node, key, approved_https_origin=pin)
                    send.assert_not_called()

            with pytest.raises(FabricError) as error:
                approve_checkpoint(broker, origin, node, key, approved_https_origin=origin)
            assert isinstance(error.value.__cause__, ssl.SSLCertVerificationError)
            if wrong_host:
                monkeypatch.setenv("SSL_CERT_FILE", str(cert))
                with pytest.raises(FabricError) as error:
                    approve_checkpoint(broker, origin, node, key, approved_https_origin=origin)
                assert isinstance(error.value.__cause__, ssl.SSLCertVerificationError)
                assert error.value.__cause__.verify_code == 64  # IP address mismatch
                return
            with monkeypatch.context() as trusted:
                trusted.setenv("SSL_CERT_FILE", str(cert))
                grant, data = approve_checkpoint(
                    broker, origin, node, key, approved_https_origin=origin
                )
            req = grant.request
            op = req["op_id"]
            write(home / "worker.json", data.decode())
            args = ("--expenses", origin, op, req["request_digest"], digest(data))
            endpoint = Path(os.environ["XDG_RUNTIME_DIR"]) / "local.sock"
            with serve_private_handoff(endpoint, broker, req):
                for phase, role in (("fork", grant.fork), ("cleanup", grant.control)):
                    assert exchange(endpoint, phase, op, role, expenses=True)["ok"]
                    denied = invoke("handoff_worker", *args)
                    assert denied.returncode == 1
                    assert json.loads(denied.stdout)["error"] == "poll_unconfirmed"
                    with monkeypatch.context() as trusted:
                        trusted.setenv("SSL_CERT_FILE", str(cert))
                        result = invoke("handoff_worker", *args)
                    assert result.returncode == 0
                    assert json.loads(result.stdout) == dict(
                        ok=True, phase=phase, result="completed"
                    )
                    slot = home / "mesh/handoffs/expenses/coffee" / op / "expenses"
                    if phase == "fork":
                        assert (slot / "parent.simstate").read_bytes() == seed
                    else:
                        assert not slot.exists()
            broker.handoff(req, grant.control, "revoke")
