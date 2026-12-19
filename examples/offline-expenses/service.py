#!/usr/bin/env python3
"""Run the checkout's expense service without installing Simbox."""

from __future__ import annotations

import runpy
from pathlib import Path

# Load by path so an installed version cannot override the checkout. Keep the
# fixture API available to importers and runpy callers without changing sys.path.
_source = Path(__file__).resolve().parents[2] / "src/simbox/examples/expenses/service.py"
_service = runpy.run_path(str(_source))
globals().update({name: value for name, value in _service.items() if not name.startswith("_")})

if __name__ == "__main__":
    _service["main"]()
