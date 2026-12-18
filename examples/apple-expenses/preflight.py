"""Read-only readiness checks for the native expense rehearsal."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
EXPECTED_RUNTIME = "27.2"
RUNTIME_ID = "com.apple.CoreSimulator.SimRuntime.iOS-27-2"
DEVICE = "com.apple.CoreSimulator.SimDeviceType.iPhone-18-Pro"


class Rejected(Exception):
    """Only static, non-sensitive diagnostics may be returned to the operator."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Rejected(message)


def command(*argv: str, timeout: int = 60) -> str:
    from simbox.core.subproc import run_bounded

    tool = shutil.which(argv[0])
    if not tool:
        raise Rejected("required tool missing")
    result = run_bounded(
        [tool, *argv[1:]],
        cwd=str(ROOT),
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SIMCTL_CHILD_"))},
            "LC_ALL": "C",
            "GIT_OPTIONAL_LOCKS": "0",
        },
        timeout=timeout,
        max_bytes=4 * 1024 * 1024,
    )
    require(result.returncode == 0, f"{argv[0]} failed")
    require(not result.stdout.startswith("[output truncated]"), "command output truncated")
    return result.stdout.strip()


def sim(*args: str) -> str:
    return command("xcrun", "simctl", *args, timeout=600 if args[0] == "bootstatus" else 60)


def checkout() -> str:
    revision = command("git", "rev-parse", "HEAD")
    require(bool(re.fullmatch("[0-9a-f]{40}", revision)), "invalid checkout revision")
    require(
        not command("git", "status", "--porcelain", "--untracked-files=normal"), "dirty checkout"
    )
    return revision


def home() -> Path:
    return Path(os.environ.get("SIMBOX_HOME", Path.home() / ".local/share/simbox")).resolve()


def check(runtime: str) -> dict[str, Any]:
    report: dict[str, Any] = dict(
        ok=False,
        live_claim=False,
        side_effects=False,
        runtime=runtime,
        expected_runtime=EXPECTED_RUNTIME,
        consent_required=True,
        architecture=platform.machine(),
        platform=platform.system(),
        os_version=platform.mac_ver()[0],
    )
    try:
        require(runtime == EXPECTED_RUNTIME, "runtime mismatch")
        require(sys.version_info >= (3, 12), "Python 3.12+ required")
        missing = [name for name in ("git", "xcrun", "xcodebuild") if not shutil.which(name)]
        report["missing_tools"] = missing
        require(not missing, "missing tools")
        require(platform.system() == "Darwin", "Apple Silicon Mac required")
        from simbox.fabric.darwin_host import probe_darwin_hardware_provenance

        require(
            probe_darwin_hardware_provenance().is_bare_metal_apple_silicon,
            "bare-metal Apple Silicon required",
        )
        report["revision"] = checkout()
        report["xcode"] = command("xcodebuild", "-version")
        require(
            bool(re.fullmatch(r"Xcode [0-9.]+\s+Build version [a-zA-Z0-9]+", report["xcode"])),
            "invalid Xcode version",
        )
        base = home()
        while not base.exists():
            base = base.parent
        require(
            min(shutil.disk_usage(p).free for p in (base, Path.home())) >= 15 * 1024**3,
            "15 GiB free space required",
        )
        runtimes = json.loads(sim("list", "runtimes", "-j"))["runtimes"]
        available = [
            {
                "version": str(r.get("version", "")),
                "build": str(r.get("build", r.get("buildVersion", ""))),
            }
            for r in runtimes
            if isinstance(r, dict)
            and r.get("isAvailable") is True
            and isinstance(r.get("version"), str)
        ]
        report["available_runtimes"] = sorted(available, key=lambda r: (r["version"], r["build"]))
        matches = [
            r
            for r in runtimes
            if isinstance(r, dict)
            and r.get("identifier") == RUNTIME_ID
            and r.get("version") == runtime
            and r.get("isAvailable") is True
        ]
        require(len(matches) == 1, "matching runtime unavailable or ambiguous")
        selected = matches[0]
        report["selected_runtime"] = {
            "version": runtime,
            "build": str(selected.get("build", selected.get("buildVersion", ""))),
        }
        types = json.loads(sim("list", "devicetypes", "-j"))["devicetypes"]
        require(any(t["identifier"] == DEVICE for t in types), "iPhone 18 Pro unavailable")
        report["ok"] = True
    except Rejected as exc:
        report["error"] = str(exc)
    except (
        ImportError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
        RuntimeError,
    ):
        report["error"] = "readiness probe failed"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", default=EXPECTED_RUNTIME)
    parser.add_argument("--json", action="store_true")
    result = check(parser.parse_args().runtime)
    sys.stdout.write(json.dumps(result) + "\n")
    raise SystemExit(0 if result["ok"] else 1)
