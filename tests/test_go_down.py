"""Small fix: "go down" alone scrolls."""

from __future__ import annotations

import pytest

from alice.reflex.instant import match_instant_command


@pytest.mark.parametrize("text, way", [("go down", "down"), ("go up", "up"), ("Go down a bit", "down")])
def test_go_down_alone_scrolls(text, way):
    plan = match_instant_command(text)
    assert plan is not None and (plan.kind, plan.arg) == ("scroll", way)


@pytest.mark.parametrize("text", ["go down the list and click Deniz", "go up to the settings page"])
def test_a_longer_go_down_is_left_to_the_screen(text):
    plan = match_instant_command(text)
    assert plan is None or plan.kind != "scroll"
