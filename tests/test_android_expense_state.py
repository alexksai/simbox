"""Exercise the APK's actual Java transitions without an Android runtime."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

JAVAC = shutil.which("javac")
JAVA = shutil.which("java")


def test_android_expense_transitions(tmp_path: Path) -> None:
    if not JAVAC or not JAVA:
        pytest.skip("JDK required for Android expense state tests")
    fixture = Path(__file__).resolve().parents[1] / "examples/offline-expenses"
    env = {**os.environ, "LC_ALL": "C"}
    subprocess.run(
        [
            JAVAC,
            "--release",
            "8",
            "-d",
            str(tmp_path),
            "ExpenseState.java",
            "ExpenseStateTest.java",
        ],
        cwd=fixture,
        env=env,
        check=True,
        timeout=30,
    )
    subprocess.run(
        [JAVA, "-ea", "-cp", str(tmp_path), "org.simbox.offlineexpenses.ExpenseStateTest"],
        env=env,
        check=True,
        timeout=15,
    )
