"""Run under pytest or directly with an isolated wheel interpreter."""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

COFFEE = {"amount": 4.5, "currency": "EUR", "description": "coffee", "id": "e-coffee"}
LUNCH = {"amount": 12.0, "currency": "EUR", "description": "lunch", "id": "e-lunch"}


@contextmanager
def service(root: Path, instance: str) -> Iterator[HTTPConnection]:
    env = {**os.environ, "LC_ALL": "C", "SIMBOX_HOME": str(root)}
    command = [sys.executable]
    if sys.flags.isolated:
        command.append("-I")
    else:
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    command.extend(
        ["-m", "simbox.examples.expenses.service", "--instance", instance, "--port", "0"]
    )
    with subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE) as proc:
        try:
            assert proc.stdout is not None
            assert select.select([proc.stdout], [], [], 10)[0]
            port = int(proc.stdout.readline())
            connection = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                yield connection
            finally:
                connection.close()
        finally:
            proc.kill()
            proc.wait(timeout=5)


def check_history(connection: HTTPConnection, expected: list[dict[str, object]]) -> None:
    connection.request("GET", "/expenses")
    with connection.getresponse() as response:
        assert response.status == 200
        assert json.loads(response.read()) == expected


def test_service_retries_in_private_copies(tmp_path: Path) -> None:
    seed = tmp_path / "coffee.json"
    original = json.dumps([COFFEE], sort_keys=True, separators=(",", ":")).encode()
    seed.write_bytes(original)
    base = tmp_path / "offline-expenses"
    for name in ("active", "sibling"):
        (base / name).mkdir(mode=0o700, parents=True)
        shutil.copyfile(seed, base / name / "expenses.json")

    with service(tmp_path, "sibling") as sibling:
        for initial, lunch_status in (([COFFEE], 201), ([COFFEE, LUNCH], 200)):
            with service(tmp_path, "active") as active:
                check_history(active, initial)
                for row, status in ((COFFEE, 200), (LUNCH, lunch_status)):
                    active.request("POST", "/expenses", json.dumps(row))
                    with active.getresponse() as response:
                        assert response.status == status
                check_history(active, [COFFEE, LUNCH])
            assert json.loads((base / "active/expenses.json").read_bytes()) == [COFFEE, LUNCH]
            check_history(sibling, [COFFEE])
            assert (base / "sibling/expenses.json").read_bytes() == seed.read_bytes() == original


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        test_service_retries_in_private_copies(Path(directory))
