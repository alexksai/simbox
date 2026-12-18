"""Replay a synthetic offline queue against isolated Linux loopback services."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import InvalidOperation
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from scripts.compare_expenses import deadline, first_difference, read_history
from simbox.core.fs import atomic_write_text
from simbox.errors import SimboxError
from simbox.fabric.simstate import create_simstate, extract_simstate

QUEUE = (
    b'[{"id":"e-coffee","amount":4.50,"currency":"EUR"},'
    b'{"id":"e-lunch","amount":12.00,"currency":"EUR"}]'
)


@contextmanager
def service() -> Iterator[int]:
    # Each listener owns its ledger. Only the two synthetic records are accepted.
    ledger: dict[str, dict[str, object]] = {}
    allowed = json.loads(QUEUE)

    class Handler(BaseHTTPRequestHandler):
        timeout = 2

        def log_message(self, *_: object) -> None:
            pass

        def do_GET(self) -> None:
            if self.path != "/expenses":
                self.send_error(404)
                return
            body = json.dumps(list(ledger.values())).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length", "-1"))
                if self.path != "/expenses" or not 0 < size <= 512:
                    raise ValueError
                item = json.loads(self.rfile.read(size))
                if item not in allowed:
                    raise ValueError
            except (ValueError, OSError):
                self.send_error(400)
                return
            ledger[item["id"]] = item
            self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def sync(port: int, queue: Path) -> None:
    for item in json.loads(queue.read_bytes())["pending"]:
        connection = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request(
                "POST", "/expenses", json.dumps(item), {"Content-Type": "application/json"}
            )
            with connection.getresponse() as response:
                if response.status != 204:
                    raise ValueError("sync failed")
        finally:
            connection.close()


def upgrade(path: Path, revision: str) -> None:
    """Migrate the synthetic queue to an envelope, preserving order."""
    pending = json.loads(path.read_bytes())
    if revision == "broken":
        pending = pending[:1]
    elif revision not in ("stable", "fixed"):
        raise ValueError("unknown revision")
    atomic_write_text(path, json.dumps({"pending": pending}))


def replay(queues: dict[str, Path], ports: dict[str, int], candidate: str) -> dict[str, object]:
    if len(set(ports.values())) != 2 or queues["baseline"].samefile(queues["candidate"]):
        raise ValueError("shared fixture")
    for role, path in queues.items():
        if path.read_bytes() != QUEUE or read_history(ports[role]):
            raise ValueError("invalid starting state")

    upgrade(queues["baseline"], "stable")
    upgrade(queues["candidate"], candidate)

    steps: dict[str, object] = {}
    report: dict[str, object] = {
        "schema_version": 1,
        "evidence": "loopback-http",
        "scope": "service-only",
        "queue_sha256": hashlib.sha256(QUEUE).hexdigest(),
        "inputs": {"baseline": "stable", "candidate": candidate, "pending": json.loads(QUEUE)},
        "steps": steps,
        "first_difference": None,
        "ok": True,
    }
    for step in ("reconnect", "retry"):
        observations: dict[str, object] = {}
        steps[step] = observations
        for role, port in ports.items():
            sync(port, queues[role])
            history = read_history(port)
            observations[role] = {key: list(map(str, values)) for key, values in history.items()}
            diff = first_difference(history)
            report[role] = "failed" if diff else "passed"
            if diff and report["ok"]:
                report["ok"] = False
                report["first_difference"] = {
                    "step": step,
                    "service": role,
                    "assertion": "each-expense-synced-once",
                    **diff,
                }
        if not report["ok"]:
            break
    return report


def run(root: Path, candidate: str) -> dict[str, object]:
    checkpoint = root / "parent.simstate"
    create_simstate(
        checkpoint,
        name="offline",
        bundle_id="org.simbox.expenses",
        files_map={"Documents/pending.json": QUEUE},
    )
    queues = {}
    for role in ("baseline", "candidate"):
        extract_simstate(checkpoint, root / role)
        queues[role] = root / role / "files/Documents/pending.json"
    with service() as base, service() as other:
        return replay(queues, {"baseline": base, "candidate": other}, candidate)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", choices=("broken", "fixed"), required=True)
    args = parser.parse_args()
    signal.signal(signal.SIGALRM, deadline)
    try:
        signal.alarm(20)
        home = Path(os.environ.get("SIMBOX_HOME", Path.home() / ".local/share/simbox"))
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=home) as root:
            report = run(Path(root), args.candidate)
    except (
        SimboxError,
        OSError,
        HTTPException,
        ValueError,
        InvalidOperation,
        RecursionError,
    ) as exc:
        json.dump(
            {
                "ok": False,
                "type": type(exc).__name__,
                "error": "invalid start or incomplete replay",
            },
            sys.stdout,
        )
        return 2
    finally:
        signal.alarm(0)
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
