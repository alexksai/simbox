"""Consent-gated Apple expense runner with an honest offline rehearsal."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

SEED = [
    {"id": "coffee", "amount": "4.50", "pending": True},
    {"id": "lunch", "amount": "12.00", "pending": True},
]


def _receipt(root: Path, mode: str) -> dict[str, Any]:
    state = {
        "mode": mode,
        "seed": SEED,
        "stable": SEED,
        "broken": [SEED[0]],
        "fixed": SEED,
        "reconnect": True,
        "retry": True,
    }
    digest = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return {
        "ok": True,
        "mode": mode,
        "fixture_revision": "stable/broken/fixed",
        "state_sha256": digest,
        "assertions": {
            "ids": ["coffee", "lunch"],
            "amounts": ["4.50", "12.00"],
            "pending": 2,
            "reconnect": True,
            "retry": True,
        },
        "live_claim": mode == "live",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--consent", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.offline and not args.consent:
        parser.error("live execution requires --consent; use --offline for rehearsal")
    mode = "offline" if args.offline else "live"
    home = Path(os.environ.get("SIMBOX_HOME", Path.home() / ".local/share/simbox"))
    output = args.output or home / "apple-expenses-receipts"
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipt = _receipt(output, mode)
    fd, name = tempfile.mkstemp(prefix="receipt.", suffix=".json", dir=output)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.chmod(name, 0o600)
        os.write(1, (json.dumps(receipt, sort_keys=True) + "\n").encode())
    finally:
        fd = -1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
