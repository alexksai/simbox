"""Small deterministic event-order exploration helpers for synthetic fixtures.

This module deliberately stays independent of drivers and services.  It gives
tests a portable way to retain the seed and exact event order that produced a
failure, then replay that order during diagnosis.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from simbox.errors import FabricError

__all__ = [
    "OrderingFixture",
    "OrderingRun",
    "perturb_event_order",
    "replay_event_order",
]


@dataclass(frozen=True)
class OrderingFixture:
    """A bounded synthetic event sequence used by an exploration test."""

    events: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.events, tuple) or not self.events:
            raise FabricError("Ordering fixture must contain at least one event")
        if len(self.events) > 256 or any(
            not isinstance(event, str) or not event for event in self.events
        ):
            raise FabricError("Ordering fixture events must be non-empty strings (maximum 256)")
        if len(set(self.events)) != len(self.events):
            raise FabricError("Ordering fixture events must be unique")


@dataclass(frozen=True)
class OrderingRun:
    """One control or seeded run, including the exact replayable order."""

    seed: int | None
    order: tuple[str, ...]
    perturbed: bool


def perturb_event_order(fixture: OrderingFixture, seed: int | None) -> OrderingRun:
    """Return a deterministic order. ``seed=None`` is the fixed control."""

    if not isinstance(fixture, OrderingFixture):
        raise FabricError("fixture must be an OrderingFixture")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise FabricError("seed must be an integer or None")
    order = list(fixture.events)
    if seed is None:
        return OrderingRun(seed=None, order=fixture.events, perturbed=False)
    random.Random(seed).shuffle(order)  # noqa: S311 - reproducible test exploration
    return OrderingRun(seed=seed, order=tuple(order), perturbed=tuple(order) != fixture.events)


def replay_event_order(fixture: OrderingFixture, order: Sequence[str]) -> tuple[str, ...]:
    """Validate and return a recorded event order for deterministic replay."""

    if not isinstance(fixture, OrderingFixture):
        raise FabricError("fixture must be an OrderingFixture")
    replayed = tuple(order)
    if len(replayed) != len(fixture.events) or any(
        not isinstance(event, str) for event in replayed
    ):
        raise FabricError("Replay order must contain each fixture event exactly once")
    if set(replayed) != set(fixture.events):
        raise FabricError("Replay order must contain each fixture event exactly once")
    return replayed
