"""Read-only readiness checks for the authorised Apple expense rehearsal."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys

EXPECTED_RUNTIME = "27.2"
REQUIRED = ("xcodebuild", "xcrun")


def check(runtime: str) -> dict[str, object]:
    result: dict[str, object] = {
        "ok": runtime == EXPECTED_RUNTIME,
        "runtime": runtime,
        "expected_runtime": EXPECTED_RUNTIME,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "tools": {name: shutil.which(name) is not None for name in REQUIRED},
        "consent_required": True,
        "side_effects": False,
    }
    if platform.system() != "Darwin":
        result["ok"] = False
        result["reason"] = "Apple Silicon Mac is required for live preflight"
    if not all(result["tools"].values()):
        result["ok"] = False
        result["reason"] = "xcodebuild and xcrun are required"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", default=EXPECTED_RUNTIME)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = check(args.runtime)
    if args.json:
        json.dump(report, sys.stdout, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
