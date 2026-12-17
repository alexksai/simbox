#!/usr/bin/env python3
"""Tiny disposable HTTP sync service for the offline-expenses demo."""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Store:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ids: set[str] = set()
        self.items: list[dict] = []

    def add(self, item: dict) -> bool:
        ident = str(item.get("id", ""))
        if not ident:
            return False
        with self.lock:
            if ident in self.ids:
                return False
            self.ids.add(ident)
            self.items.append(item)
            return True


class Handler(BaseHTTPRequestHandler):
    store = Store()

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path != "/expenses":
            self.send_error(404)
            return
        body = json.dumps(self.store.items, sort_keys=True).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/expenses":
            self.send_error(404)
            return
        try:
            item = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        except (ValueError, TypeError):
            self.send_error(400)
            return
        if not isinstance(item, dict) or not self.store.add(item):
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(201)
        self.end_headers()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=0)
    a = p.parse_args()
    s = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(s.server_address[1], flush=True)
    s.serve_forever()


if __name__ == "__main__":
    main()
