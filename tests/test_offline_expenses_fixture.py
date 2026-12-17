from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parents[1] / "examples" / "offline-expenses"


def test_fixture_sources_are_self_contained() -> None:
    assert "org.simbox.offlineexpenses" in (ROOT / "AndroidManifest.xml").read_text()
    assert "pending=coffee" in (ROOT / "build.sh").read_text()


def test_sync_service_is_duplicate_safe(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "service.py"), "--port", "0", "--data-dir", str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    port = int(proc.stdout.readline().strip())
    try:
        payload = json.dumps({"id": "e1", "amount": 4.5}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/expenses",
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        assert urllib.request.urlopen(req, timeout=2).status  # noqa: S310 == 201  # noqa: S310
        assert urllib.request.urlopen(req, timeout=2).status  # noqa: S310 == 200  # noqa: S310
        data = json.loads(
            urllib.request.urlopen(f"http://127.0.0.1:{port}/expenses", timeout=2).read()
        )
        assert data == [{"amount": 4.5, "id": "e1"}]
    finally:
        proc.terminate()
        proc.wait(timeout=2)


def test_sync_service_rejects_huge_amount_and_conflict(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "service.py"), "--port", "0", "--data-dir", str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    port = int(proc.stdout.readline().strip())
    try:

        def post(item: object) -> int:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/expenses",
                data=json.dumps(item).encode(),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                return urllib.request.urlopen(req, timeout=2).status  # noqa: S310
            except urllib.error.HTTPError as exc:
                return exc.code

        assert post({"id": "huge", "amount": 10**400}) == 400
        assert post({"id": "same", "amount": 1}) == 201
        assert post({"id": "same", "amount": 2}) == 409
    finally:
        proc.terminate()
        proc.wait(timeout=2)


def test_default_instances_are_private(tmp_path: Path) -> None:
    env = {**__import__("os").environ, "SIMBOX_HOME": str(tmp_path)}
    procs = [
        subprocess.Popen(
            [sys.executable, str(ROOT / "service.py"), "--port", "0"],
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )
        for _ in range(2)
    ]
    try:
        ports = [int(p.stdout.readline().strip()) for p in procs if p.stdout]
        assert len(ports) == 2
        assert len(list((tmp_path / "offline-expenses").iterdir())) == 2
    finally:
        for p in procs:
            p.terminate()
            p.wait(timeout=2)
