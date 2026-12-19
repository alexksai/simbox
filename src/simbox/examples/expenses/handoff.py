"""Public example API for the shared, fixed expenses checkpoint."""

from __future__ import annotations

from simbox.fabric.expense_handoff import (
    CAMERA,
    PACKAGE,
    ExpenseIdentity,
    produce_expenses,
    verified_expenses,
)

__all__ = ["CAMERA", "PACKAGE", "ExpenseIdentity", "produce_expenses", "verified_expenses"]
