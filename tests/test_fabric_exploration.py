from __future__ import annotations

import pytest

from simbox.errors import FabricError
from simbox.fabric.exploration import (
    OrderingFixture,
    perturb_event_order,
    replay_event_order,
)


def test_seeded_order_is_repeatable_and_replayable() -> None:
    fixture = OrderingFixture(("write-local", "upload", "ack"))
    first = perturb_event_order(fixture, 7)
    second = perturb_event_order(fixture, 7)

    assert first == second
    assert first.perturbed is True
    assert replay_event_order(fixture, first.order) == first.order


def test_control_keeps_known_safe_order() -> None:
    fixture = OrderingFixture(("write-local", "upload", "ack"))
    control = perturb_event_order(fixture, None)

    assert control.order == fixture.events
    assert control.perturbed is False

    def fails(order: tuple[str, ...]) -> bool:
        return order.index("ack") < order.index("upload")

    assert fails(control.order) is False
    assert fails(perturb_event_order(fixture, 7).order) is True


def test_replay_rejects_missing_or_unknown_events() -> None:
    fixture = OrderingFixture(("a", "b"))
    with pytest.raises(FabricError):
        replay_event_order(fixture, ("a", "a"))
    with pytest.raises(FabricError):
        replay_event_order(fixture, ("a", "b", "c"))
