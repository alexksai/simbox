"""Synthetic XML shaped like the fixture UI. No device or APK execution."""

from __future__ import annotations

import pytest

from simbox.errors import FabricError
from simbox.fabric.expense_snapshot import observe_expenses

PACKAGE = "org.simbox.offlineexpenses.run_1"
COFFEE = "coffee  4.50 EUR&#10;"
LUNCH = "lunch  12.00 EUR&#10;"


def screen(variant: str, rows: str) -> bytes:
    def node(kind: str, text: str) -> str:
        return f'<node package="{PACKAGE}" class="android.widget.{kind}" text="{text}"/>'

    return (
        f'<hierarchy><node package="{PACKAGE}" class="android.widget.LinearLayout">'
        + node("TextView", f"Offline Expenses ({variant})")
        + node("TextView", rows)
        + node("Button", "RECONNECT AND SYNC")
        + node("TextView", "Pending locally")
        + "</node></hierarchy>"
    ).encode()


def history(variant: str, rows: str) -> str:
    state = observe_expenses(
        screen(variant, rows), package=PACKAGE, variant=variant, apk_sha256="a" * 64
    )
    assert state.apk_sha256 == "a" * 64
    return state.history_sha256


def test_synthetic_retained_and_clean_controls() -> None:
    baseline = history("old", COFFEE + LUNCH)
    for variant in ("stable", "broken", "fixed"):
        assert history(variant, LUNCH + COFFEE) == baseline
        retained = COFFEE if variant == "broken" else COFFEE + LUNCH
        assert (history(variant, retained) == baseline) == (variant != "broken")
    assert history("fixed", COFFEE + LUNCH + LUNCH) != baseline
    assert history("stable", COFFEE + LUNCH.replace("12", "13")) != baseline


@pytest.mark.parametrize(
    "xml",
    [
        b"<hierarchy>",
        b"<!DOCTYPE hierarchy><hierarchy/>",
        b"x" * 262145,
        screen("old", ""),
        screen("old", COFFEE + "lunch"),
        screen("fixed", COFFEE),
        screen("old", COFFEE).replace(PACKAGE.encode(), b"other"),
        screen("old", COFFEE).replace(
            f'package="{PACKAGE}" class="android.widget.TextView" text="coffee'.encode(),
            b'package="other" class="android.widget.TextView" text="coffee',
        ),
        screen("old", COFFEE).replace(
            b' class="android.widget.TextView" text="coffee',
            b' visible-to-user="false" class="android.widget.TextView" text="coffee',
        ),
        screen("old", COFFEE).replace(b"Pending locally", b"Syncing"),
        screen("old", COFFEE).replace(b"</node>", b"<node/></node>"),
    ],
    ids=[
        "truncated",
        "doctype",
        "oversized",
        "empty",
        "partial-row",
        "stale-build",
        "wrong-app",
        "foreign-listing",
        "hidden",
        "syncing",
        "extra-node",
    ],
)
def test_reject_unusable_evidence(xml: bytes) -> None:
    with pytest.raises(FabricError):
        observe_expenses(xml, package=PACKAGE, variant="old", apk_sha256="a" * 64)


@pytest.mark.parametrize("nested", [False, True], ids=["sibling", "descendant"])
def test_window_package_ownership(nested: bool) -> None:
    wrapper = f'<node package="{PACKAGE}" class="android.widget.FrameLayout">'.encode()
    sibling = f'<node package="{PACKAGE}" class="android.view.View"/>'.encode()
    if nested:
        sibling = wrapper + sibling + b"</node>"
    xml = screen("old", COFFEE + LUNCH).replace(b"<hierarchy>", b"<hierarchy>" + wrapper)
    xml = xml.replace(b"</hierarchy>", sibling + b"</node></hierarchy>")
    state = observe_expenses(xml, package=PACKAGE, variant="old", apk_sha256="a" * 64)
    assert state.history_sha256 == history("old", COFFEE + LUNCH)
    mixed = xml.replace(
        f'package="{PACKAGE}" class="android.view.View"'.encode(),
        b'package="other" class="android.view.View"',
    )
    with pytest.raises(FabricError):
        observe_expenses(mixed, package=PACKAGE, variant="old", apk_sha256="a" * 64)
