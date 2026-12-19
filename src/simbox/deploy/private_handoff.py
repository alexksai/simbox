"""Operator-scoped MeshBroker access over a short-lived private Unix socket."""

from __future__ import annotations

import json
import os
import socketserver
import stat
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

from simbox.errors import FabricError

_MAX = 16 * 1024
_ACTIONS = frozenset({"discover", "dry_run", "fork", "events", "cancel", "cleanup"})
_ROLES = {
    "events": "view",
    "dry_run": "fork",
    "fork": "fork",
    "cancel": "control",
    "cleanup": "control",
}


def _private_parent(path: Path) -> None:
    parent = path.parent
    st = parent.stat()
    if st.st_uid != os.geteuid() or not stat.S_ISDIR(st.st_mode) or st.st_mode & 0o077:
        raise FabricError("Private handoff socket unavailable")
    if path.exists() or path.is_symlink():
        raise FabricError("Private handoff socket already exists")


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        server = self.server
        if not isinstance(server, PrivateHandoff):
            return
        try:
            raw = self.rfile.readline(_MAX + 1)
            if len(raw) > _MAX or not raw.endswith(b"\n"):
                raise ValueError
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError
            result = server.dispatch(payload)
        except Exception:
            result = {"ok": False, "error": "handoff request denied"}
        with suppress(OSError):
            self.wfile.write(
                json.dumps(result, sort_keys=True, separators=(",", ":")).encode() + b"\n"
            )


class PrivateHandoff(socketserver.ThreadingUnixStreamServer):
    """One operator-approved immutable request, served locally until closed."""

    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self, endpoint: Path, broker: Any, request: dict[str, Any], *, timeout: float = 5.0
    ) -> None:
        _private_parent(endpoint)
        if not isinstance(request, dict) or not isinstance(request.get("op_id"), str):
            raise FabricError("Invalid handoff request")
        self.endpoint = endpoint
        self.broker = broker
        self.request = json.loads(json.dumps(request, sort_keys=True))
        self.timeout = timeout
        self._lock = threading.Lock()
        super().__init__(str(endpoint), _Handler)
        os.chmod(endpoint, 0o600)

    def dispatch(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if action == "discover":
            return {"ok": True, "actions": sorted(_ACTIONS - {"discover"}), "roles": dict(_ROLES)}
        if action not in _ACTIONS or action == "discover":
            return {"ok": False, "error": "handoff request denied"}
        if payload.get("op_id") != self.request.get("op_id"):
            return {"ok": False, "error": "handoff request denied"}
        credential = payload.get("credential")
        if not isinstance(credential, str) or len(credential) > 128:
            return {"ok": False, "error": "handoff request denied"}
        after = payload.get("after", 0)
        if type(after) is not int or after < 0 or after > 1_000_000:
            return {"ok": False, "error": "handoff request denied"}
        try:
            with self._lock:
                result = self.broker.handoff(self.request, credential, action, after=after)
            return {"ok": True, "result": result}
        except Exception:
            return {"ok": False, "error": "handoff request denied"}

    def close(self) -> None:
        try:
            super().server_close()
        finally:
            with suppress(FileNotFoundError):
                self.endpoint.unlink()


def serve_private_handoff(endpoint: Path, broker: Any, request: dict[str, Any]) -> PrivateHandoff:
    """Create and start an operator-managed socket context."""
    server = PrivateHandoff(endpoint, broker, request)
    threading.Thread(
        target=server.serve_forever, name="simbox-private-handoff", daemon=True
    ).start()
    return server


__all__ = ["PrivateHandoff", "serve_private_handoff"]
