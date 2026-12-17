"""Compare two disposable offline-expenses services after reconnect or retry."""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
from decimal import Decimal, InvalidOperation
from http.client import HTTPConnection, HTTPException
from types import FrameType

EXPECTED = {"e-coffee": Decimal("4.50"), "e-lunch": Decimal("12.00")}
MAX_BYTES = 65536


def deadline(signum: int, frame: FrameType | None) -> None:
    raise TimeoutError


def read_history(port: int) -> dict[str, list[Decimal]]:
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/expenses")
        with connection.getresponse() as response:
            if response.status != 200 or response.length is None or response.length > MAX_BYTES:
                raise ValueError
            body = response.read()
    finally:
        connection.close()
    rows = json.loads(body.decode("utf-8"), parse_float=Decimal, parse_int=Decimal)
    if not isinstance(rows, list):
        raise ValueError
    history: dict[str, list[Decimal]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError
        key, amount = row.get("id"), row.get("amount")
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", key)
            or not isinstance(amount, Decimal)
            or amount <= 0
            or row.get("currency") != "EUR"
        ):
            raise ValueError
        history.setdefault(key, []).append(amount)
    return history


def first_difference(history: dict[str, list[Decimal]]) -> dict[str, object] | None:
    for key, expected in EXPECTED.items():
        values = history.get(key, [])
        if len(values) != 1:
            return {
                "id": key,
                "reason": "duplicated" if values else "missing",
                "expected_count": 1,
                "observed_count": len(values),
            }
        if values[0] != expected:
            return {
                "id": key,
                "reason": "amount",
                "expected": str(expected),
                "observed": str(values[0]),
            }
    extras = history.keys() - EXPECTED.keys()
    if extras:
        return {"id": min(extras), "reason": "unexpected"}
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=int, required=True, metavar="PORT")
    parser.add_argument("--candidate", type=int, required=True, metavar="PORT")
    parser.add_argument("--step", choices=("reconnect", "retry"), default="reconnect")
    args = parser.parse_args()
    ports = {"baseline": args.baseline, "candidate": args.candidate}
    if len(set(ports.values())) != 2 or not all(1 <= p <= 65535 for p in ports.values()):
        parser.error("use distinct loopback ports in 1..65535")

    report: dict[str, object] = {
        "schema_version": 1,
        "step": args.step,
        "evidence": "loopback-http",
        "first_difference": None,
    }
    signal.signal(signal.SIGALRM, deadline)
    for role, port in ports.items():
        try:
            signal.alarm(5)
            history = read_history(port)
        except (OSError, HTTPException, ValueError, InvalidOperation, RecursionError):
            json.dump(
                {"ok": False, "error": "unavailable or invalid history", "service": role},
                sys.stdout,
            )
            return 2
        finally:
            signal.alarm(0)
        diff = first_difference(history)
        report[role] = "failed" if diff else "passed"
        if diff and report["first_difference"] is None:
            report["first_difference"] = {"service": role, **diff}
    report["ok"] = report["first_difference"] is None
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
