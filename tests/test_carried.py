"""A thing that a busy program picks up late is still carried to its place, and one that stayed behind is told
(alice/tools/carried.py). Windows is played here: it carries from a moment after the press until the release."""

import time

import pytest

from alice.tools import carried, hands
from tests.test_hands import desk  # noqa: F401  (the fixture)


class Clock:
    """The clock of the drags and of Windows here: it goes on only when ALICE waits, so a slow machine is not a late pick-up,
    and how long a call took is how long it waited."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    perf_counter = monotonic

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.0)

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def windows(desk, monkeypatch):  # noqa: F811
    """`late[n]`: s after the press until the n-th thing is picked up; None: never, like a slider."""
    state = {"press": 0.0, "n": -1, "up": 0.0, "dropped": []}
    late: list = []
    clock = Clock()

    def on(name):
        if name == "down":
            state.update(press=clock.now, n=state["n"] + 1, up=0.0)
        elif name == "up":
            if carrying():
                state["dropped"].append(state["n"])
            state["up"] = clock.now

    def carrying():
        wait = late[state["n"]] if 0 <= state["n"] < len(late) else None
        return wait is not None and not state["up"] and clock.now - state["press"] >= wait

    desk.pg.on_call = on
    monkeypatch.setattr(carried, "carrying", carrying)
    monkeypatch.setattr(carried, "time", clock)
    monkeypatch.setattr(hands, "time", clock)
    monkeypatch.setattr(carried, "in_front", lambda: 7)
    monkeypatch.setattr(carried, "IDLE", set())
    shown = {"there": True}
    monkeypatch.setattr(hands, "shows_at", lambda *a: shown["there"])  # a line or a slider is seen where the mouse went
    pictures = iter(range(1000))
    monkeypatch.setattr(hands, "picture", lambda monitor: next(pictures))
    monkeypatch.setattr(hands, "what_changed", lambda *a, **k: True)
    desk.late, desk.dropped, desk.clock, desk.shown = late, state["dropped"], clock, shown
    return desk


def card(n):
    return {"do": "drag", "points": [[100 * n, 100], [500, 900]], "seconds": 0.05}


def test_a_thing_picked_up_late_is_waited_for(windows):
    windows.late[:] = [0.02, 0.5, 0.02]
    text = windows.do(card(1), card(2), card(3))
    assert windows.dropped == [0, 1, 2] and hands.NOT_SEEN not in text
    # Each is moved a little where it goes, or the page may never hear that it is there; and it is let go right there
    ends = [i for i, c in enumerate(windows.pg.calls) if c[0] == "up"]
    before = [windows.pg.calls[i - 1][1:] for i in ends]
    beside = [sum(c[0] == "drag" and c[1:] == (x - 12, y) for c in windows.pg.calls[i - 5:i]) for i, (x, y) in zip(ends, before)]
    assert len(set(before)) == 1 and beside == [1, 1, 1]


@pytest.mark.parametrize("late, which", [([0.02, None, 0.02], "step 2 was not"), ([None, 0.02, 0.02], "step 1 was not"),
                                         ([0.02, None, None], "steps 2, 3 were not")])
def test_a_thing_that_stayed_behind_does_not_come_back_as_done(windows, late, which):
    windows.late[:] = late
    text = windows.do(card(1), card(2), card(3))
    assert which in text and hands.NOT_SEEN in text and hands.CHANGED not in text and hands.unclear(text)
    assert windows.ctx.state["last_outcome"].unverified


def test_lines_and_sliders_are_not_waited_for(windows, monkeypatch):
    """Nothing is picked up when she draws a line or moves a slider: the call takes as long as where nothing can be seen. On the
    controlled clock, so that a slow machine is not taken for waiting (#1790)."""
    windows.late[:] = [None] * 6
    start = windows.clock.now
    text = windows.do(*[card(n) for n in range(1, 7)])
    took = windows.clock.now - start
    assert hands.CHANGED in text and "picked up" not in text
    monkeypatch.setattr(carried, "carrying", lambda: None)
    start = windows.clock.now
    windows.do(*[card(n) for n in range(1, 7)])
    assert took == pytest.approx(windows.clock.now - start, abs=0.01) and took < 2


def test_elsewhere_than_on_windows_a_drag_is_as_it_was(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(carried.sys, "platform", "linux")
    assert carried.carrying() is None
    assert "picked up" not in desk.do(card(1), card(2))


def test_the_first_thing_is_waited_for_when_nothing_shows_that_it_is_a_line(windows):
    """The first two cards of eight stayed behind: until one was picked up, none was given more than a moment."""
    windows.shown["there"] = False
    windows.late[:] = [0.7, 0.02]
    text = windows.do(card(1), card(2))
    assert windows.dropped == [0, 1] and hands.NOT_SEEN not in text


def test_a_game_that_is_swiped_is_waited_for_once(windows):
    windows.shown["there"] = False
    windows.late[:] = [None] * 2 + [0.02, 0.7]

    def took(*steps):
        start = windows.clock.now
        windows.do(*steps)
        return windows.clock.now - start

    first, second = took(card(1)), took(card(1))
    assert first >= carried.LATE and second < first - 0.5 and carried.IDLE == {7}
    windows.do(card(1))  # once something was picked up there, things are waited for again
    windows.do(card(2))
    assert windows.dropped == [2, 3] and not carried.IDLE


def test_what_a_drag_shows_is_looked_for_where_the_mouse_is(monkeypatch):
    from PIL import Image

    screen, was = hands.Region(0, 0, 1000, 800), Image.new("RGB", (1000, 800), "white")
    now = was.copy()
    now.paste("black", (90, 90, 110, 110))  # the card is lit up where it was taken
    monkeypatch.setattr(hands, "picture", lambda monitor: now)
    assert hands.shows_at(screen, 1, was, (100, 100)) and not hands.shows_at(screen, 1, was, (600, 500))


def test_a_place_gets_time_to_say_that_it_takes_the_thing(windows):
    """A page that needed 0.1 s for that got no card: the button was up again after 0.05 s, and the step came back as done."""
    windows.late[:] = [0.02, 0.02]
    at, played = {"down": [], "up": []}, windows.pg.on_call

    def heard(name):
        if name in at:
            at[name].append(windows.clock.now)
        played(name)

    windows.pg.on_call = heard
    windows.do(card(1), card(2))
    way = 0.05  # s, as the card says
    assert windows.dropped == [0, 1] and min(up - down - way for down, up in zip(at["down"], at["up"])) >= 0.2
