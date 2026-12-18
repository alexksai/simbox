from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "case",
    ["new", "repeat", "collision", "damaged", "disabled", "wrong-ref", "wrong-sha", "offline"],
)
def test_nightly_publish(tmp_path: Path, case: str) -> None:
    sha = "a" * 40
    tag = f"nightly-{sha}"
    bundle = tmp_path / "nightly" / tag
    bundle.mkdir(parents=True)
    wheel = bundle / "simbox-example.whl"
    wheel.write_bytes(b"test")
    sums = bundle / "SHA256SUMS"
    sums.write_text(f"{hashlib.sha256(wheel.read_bytes()).hexdigest()}  {wheel.name}\n")
    assets = [
        {"name": path.name, "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in (wheel, sums)
    ]
    if case == "damaged":
        assets[0]["digest"] = "wrong"
    refs = [
        {"ref": f"refs/tags/{tag}", "object": {"sha": "b" * 40 if case == "collision" else sha}}
    ]
    for name, body in {
        "git": 'echo "$GITHUB_SHA"',
        "gh": r"""
echo "$*" >> "$SIMBOX_HOME/calls"
case "$*" in
  api\ */matching-refs/*) echo "$REFS" ;;
  api\ */releases/tags/*) echo "$RELEASE" ;;
  release\ create*) exit 0 ;;
  *) exit 1 ;;
esac
""",
    }.items():
        program = tmp_path / name
        program.write_text("#!/bin/bash\n" + body)
        program.chmod(0o700)
    result = subprocess.run(
        ["bash", "scripts/nightly-publish.sh"],
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "SIMBOX_HOME": str(tmp_path),
            "GITHUB_SHA": sha,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main" if case == "wrong-ref" else "refs/heads/testing",
            "GITHUB_REPOSITORY": "example/simbox",
            "REVIEWED_SHA": "b" * 40 if case == "wrong-sha" else sha,
            "PUBLISH": "false" if case == "disabled" else "true",
            "REFS": "invalid" if case == "offline" else json.dumps([] if case == "new" else refs),
            "RELEASE": json.dumps({"prerelease": True, "draft": False, "assets": assets}),
        },
        timeout=10,
        check=False,
    )
    assert (result.returncode == 0) == (case in {"new", "repeat"})
    calls = tmp_path / "calls"
    log = calls.read_text() if calls.exists() else ""
    if case == "new":
        assert (
            f"release create {tag} --repo example/simbox --target {sha} --prerelease --latest=false"
            in log
        )
    else:
        assert "release create" not in log
