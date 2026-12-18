from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "case",
    [
        "new",
        "repeat",
        "collision",
        "wrong-tag",
        "draft",
        "stable",
        "damaged-sums",
        "damaged",
        "bad-checksum",
        "disabled",
        "wrong-ref",
        "wrong-sha",
        "offline",
    ],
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
    if case == "damaged-sums":
        assets[1]["digest"] = "wrong"
    if case == "bad-checksum":
        wheel.write_bytes(b"changed")
    refs = [
        {"ref": f"refs/tags/{tag}", "object": {"sha": "b" * 40 if case == "collision" else sha}}
    ]
    if case == "wrong-tag":
        refs[0]["ref"] = f"refs/tags/{tag}-other"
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
    # Only expose the commands used by the publisher. Exercise the real shell
    # control flow without requiring jq or GNU command-line tools on the host.
    for name, body in {
        "sha256sum": """
path = Path(sys.argv[1])
print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name, sep="  ")
""",
        "cmp": """
assert sys.argv[1] == "-"
sys.exit(sys.stdin.buffer.read() != Path(sys.argv[2]).read_bytes())
""",
        "cut": """
assert sys.argv[1:3] == ["-d ", "-f1"]
line = Path(sys.argv[3]).read_text() if len(sys.argv) == 4 else sys.stdin.read()
print(line.split(" ", 1)[0])
""",
        "jq": """
# Model the three jq -e queries using their input and --arg bindings.
data = json.load(sys.stdin)
args = sys.argv[2:-1]
bindings = dict(zip(args[1::3], args[2::3], strict=True))
if not bindings:
    sys.exit(data != [])
if "tag" in bindings:
    sys.exit(data != [{"ref": bindings["tag"], "object": {"sha": bindings["sha"]}}])
expected = {bindings["wheel"]: bindings["hash"], "SHA256SUMS": bindings["sums"]}
assets = {item["name"]: item["digest"] for item in data["assets"]}
sys.exit(not data["prerelease"] or data["draft"] or assets != expected)
""",
    }.items():
        program = tmp_path / name
        if name == "jq" and os.environ.get("SIMBOX_TEST_REAL_JQ") == "1":
            # CI uses the Ubuntu runner's jq to evaluate the actual release filters.
            program.symlink_to("/usr/bin/jq")
            continue
        program.write_text('#!/bin/bash\nexec "$TEST_PYTHON" -I "$0.py" "$@"\n')
        program.with_suffix(".py").write_text(
            "import hashlib, json, sys\nfrom pathlib import Path\n" + body
        )
        program.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", "scripts/nightly-publish.sh"],
        env={
            "PATH": str(tmp_path),
            "TEST_PYTHON": sys.executable,
            "SIMBOX_HOME": str(tmp_path),
            "GITHUB_SHA": sha,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main" if case == "wrong-ref" else "refs/heads/testing",
            "GITHUB_REPOSITORY": "example/simbox",
            "REVIEWED_SHA": "b" * 40 if case == "wrong-sha" else sha,
            "PUBLISH": "false" if case == "disabled" else "true",
            "REFS": "invalid" if case == "offline" else json.dumps([] if case == "new" else refs),
            "RELEASE": json.dumps(
                {"prerelease": case != "stable", "draft": case == "draft", "assets": assets}
            ),
        },
        timeout=10,
        check=False,
    )
    assert (result.returncode == 0) == (case in {"new", "repeat"})
    calls = tmp_path / "calls"
    log = calls.read_text() if calls.exists() else ""
    if case == "bad-checksum":
        assert not log
    if case == "new":
        assert (
            f"release create {tag} --repo example/simbox --target {sha} --prerelease --latest=false"
            in log
        )
    else:
        assert "release create" not in log
