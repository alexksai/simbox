"""Keep the standalone expense fixture usable without a Simbox install."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/offline-expenses/service.py"


def test_service_copies_match() -> None:
    assert SCRIPT.read_bytes() == (ROOT / "src/simbox/examples/expenses/service.py").read_bytes()


def test_standalone_service(tmp_path: Path) -> None:
    shutil.copyfile(SCRIPT, tmp_path / "service.py")
    subprocess.run(
        [sys.executable, "-I", "-S", "service.py", "--help"],
        cwd=tmp_path,
        check=True,
        timeout=10,
    )


def test_service_import(tmp_path: Path) -> None:
    shutil.copyfile(SCRIPT, tmp_path / "service.py")
    probe = """
import pickle
import sys
sys.path.insert(0, ".")
import service

assert service.Store.__module__ == "service"
assert pickle.loads(pickle.dumps(service.Store)) is service.Store
service.valid_amount = lambda amount: False
try:
    service.validate_item({"id": "coffee", "amount": 100})
except ValueError as exc:
    assert str(exc) == "amount"
else:
    raise AssertionError("validate_item ignored the replacement valid_amount")
"""
    subprocess.run([sys.executable, "-I", "-S", "-c", probe], cwd=tmp_path, check=True, timeout=10)
