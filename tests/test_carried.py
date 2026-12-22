"""A thing that a busy program picks up late is still carried to its place, and one that stayed behind is told
(alice/tools/carried.py). Windows is played here: it carries from a moment after the press until the release."""

import time

import pytest

from alice.tools import carried, hands
from tests.test_hands import desk  # noqa: F401  (the fixture)


@pytest.fixture
def windows(desk, monkeypatch):  # noqa: F811
    """`late[n]`: s after the press until the n-th thing is picked up; None: never, like a slider."""
    state = {"press": 0.0, "n": -1, "up": 0.0, "dropped": []}
    late: list = []

    def on(name):
        if name == "down":
            state.update(press=time.monotonic(), n=state["n"] + 1, up=0.0)
        elif name == "up":
            if carrying():
                state["dropped"].append(state["n"])
            state["up"] = time.monotonic()

    def carrying():
        wait = late[state["n"]] if 0 <= state["n"] < len(late) else None
        return wait is not None and not state["up"] and time.monotonic() - state["press"] >= wait

    desk.pg.on_call = on
    monkeypatch.setattr(carried, "carrying", carrying)
    pictures = iter(range(1000))
    monkeypatch.setattr(hands, "picture", lambda monitor: next(pictures))
    monkeypatch.setattr(hands, "what_changed", lambda *a, **k: True)
    desk.late, desk.dropped = late, state["dropped"]
    return desk


def card(n):
    return {"do": "drag", "points": [[100 * n, 100], [500, 900]], "seconds": 0.05}


def test_a_thing_picked_up_late_is_waited_for(windows):
    windows.late[:] = [0.02, 0.5, 0.02]
    text = windows.do(card(1), card(2), card(3))
    assert windows.dropped == [0, 1, 2] and hands.NOT_SEEN not in text
    # The late one is moved a little where it goes, or the page never hears that it is there; and it is let go right there
    ends = [i for i, c in enumerate(windows.pg.calls) if c[0] == "up"]
    before = [windows.pg.calls[i - 1][1:] for i in ends]
    beside = [sum(c[0] == "drag" and c[1:] == (x - 12, y) for c in windows.pg.calls[i - 5:i]) for i, (x, y) in zip(ends, before)]
    assert len(set(before)) == 1 and beside == [0, 1, 0]


@pytest.mark.parametrize("late, which", [([0.02, None, 0.02], "step 2 was not"), ([None, 0.02, 0.02], "step 1 was not"),
                                         ([0.02, None, None], "steps 2, 3 were not")])
def test_a_thing_that_stayed_behind_does_not_come_back_as_done(windows, late, which):
    windows.late[:] = late
    text = windows.do(card(1), card(2), card(3))
    assert which in text and hands.NOT_SEEN in text and hands.CHANGED not in text and hands.unclear(text)
    assert windows.ctx.state["last_outcome"].unverified


def test_lines_and_sliders_are_not_waited_for(windows):
    windows.late[:] = [None] * 6
    start = time.monotonic()
    text = windows.do(*[card(n) for n in range(1, 7)])
    assert time.monotonic() - start < 2 and hands.CHANGED in text and "picked up" not in text


def test_elsewhere_than_on_windows_a_drag_is_as_it_was(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(carried.sys, "platform", "linux")
    assert carried.carrying() is None
    assert "picked up" not in desk.do(card(1), card(2))
