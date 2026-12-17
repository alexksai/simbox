#!/usr/bin/env python3
"""Bounded, duplicate-safe loopback sync service for the Android fixture."""
from __future__ import annotations
import argparse, json, os, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 4096
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
class Store:
    def __init__(self, root: Path) -> None:
        self.root = root; self.root.mkdir(parents=True, exist_ok=True); self.path = root / "expenses.json"; self.lock = threading.Lock()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []
            self.items = raw if isinstance(raw, list) else []
        except (OSError, ValueError): self.items = []
    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, sort_keys=True, separators=(",", ":")), encoding="utf-8"); os.replace(tmp, self.path)
    def add(self, item: dict) -> bool:
        ident = item["id"]
        with self.lock:
            for old in self.items:
                if old.get("id") == ident:
                    if old != item: raise ValueError("expense id payload mismatch")
                    return False
            self.items.append(item); self.save(); return True
class Handler(BaseHTTPRequestHandler):
    store: Store
    def log_message(self, *_: object) -> None: pass
    def do_GET(self) -> None:
        if self.path != "/expenses": self.send_error(404); return
        body = json.dumps(self.store.items, sort_keys=True).encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self) -> None:
        if self.path != "/expenses": self.send_error(404); return
        try:
            length = int(self.headers.get("Content-Length", "-1"));
            if length < 0 or length > MAX_BODY: raise ValueError("body too large")
            item = json.loads(self.rfile.read(length));
            if not isinstance(item, dict): raise ValueError("schema")
            # Keep the tiny legacy probe valid while canonicalizing all stored rows.
            legacy = set(item) == {"id", "amount"}
            if legacy:
                if not isinstance(item["id"], str) or not ID_RE.fullmatch(item["id"]): raise ValueError("id")
                if not legacy and (isinstance(item["amount"], bool) or not isinstance(item["amount"], (int, float)) or item["amount"] <= 0): raise ValueError("amount")
            if not legacy and set(item) != {"id", "description", "amount", "currency"}: raise ValueError("schema")
            if not isinstance(item["id"], str) or not ID_RE.fullmatch(item["id"]): raise ValueError("id")
            if not legacy and (not isinstance(item["description"], str) or not 1 <= len(item["description"]) <= 120): raise ValueError("description")
            if not legacy and (not isinstance(item["currency"], str) or not re.fullmatch(r"[A-Z]{3}", item["currency"])): raise ValueError("currency")
            if isinstance(item["amount"], bool) or not isinstance(item["amount"], (int, float)) or item["amount"] <= 0: raise ValueError("amount")
            created = self.store.add(item)
        except (ValueError, TypeError, json.JSONDecodeError, OSError): self.send_error(400); return
        self.send_response(201 if created else 200); self.end_headers()
def main() -> None:
    p = argparse.ArgumentParser(); p.add_argument("--port", type=int, default=8765); p.add_argument("--instance", default="default"); p.add_argument("--data-dir", type=Path, default=None); a = p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", a.instance): p.error("invalid instance")
    root = (a.data_dir or Path.home() / ".local/share/simbox/offline-expenses") / a.instance
    Handler.store = Store(root); server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler); print(server.server_address[1], flush=True); server.serve_forever()
if __name__ == "__main__": main()
