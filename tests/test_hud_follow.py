"""Drawings stay on what they are about, or go (alice/hud/follow.py). The desktop is a fake one."""

from __future__ import annotations

from alice.hud.follow import COVERED, HIDDEN, Eyes, Follower, Mark, overlap

BUTTON = (100.0, 100.0, 200.0, 130.0)


class Desk:
    """One window (7) with one button in it, and a picture for every place."""

    def __init__(self):
        self.button: tuple | None = BUTTON
        self.win: tuple | None = (0.0, 0.0, 800.0, 600.0)
        self.top = 7
        self.visible = True
        self.content = 50
        self.now = 0.0
        self.sent: list[dict] = []
        eyes = Eyes(control=lambda r: ("btn", "Kaydet", self.button) if self.button and overlap(r, self.button) > 0.38 else None,
                    box=lambda c: self.button, window=lambda x, y: self.top, window_box=lambda h: self.win, patch=self.patch)
        eyes.there = lambda c, r: self.visible
        self.f = Follower(self.sent.append, eyes, clock=lambda: self.now, thread=False)

    def patch(self, r):
        from PIL import Image

        return Image.new("L", (40, 40), self.content)

    def put(self, key="a", rect=(96, 98, 206, 133), group=0, snap=True, life=10):
        m = Mark(key, tuple(map(float, rect)), self.now + life, group=group, snap=snap)
        self.f.place([m])
        return m

    def look(self, n=1):
        self.sent.clear()
        for _ in range(n):
            self.f.look()
        return self.sent


def test_a_box_that_is_a_little_off_lands_on_the_control():
    d = Desk()
    m = d.put()
    assert m.rect == BUTTON and m.name == "Kaydet"
    big = d.put("b", (0, 0, 700, 500))
    assert big.rect == (0, 0, 700, 500) and big.name == "", "a box round something else stays as it was given"


def test_scrolled_with_its_control_and_gone_with_it():
    d = Desk()
    d.put()
    assert d.look(3) == []
    d.button = (100.0, 60.0, 200.0, 90.0)
    assert d.look() == [{"kind": "move", "id": "a", "dx": 0.0, "dy": -40.0}]
    assert d.look() == []
    d.button = None
    assert d.look() == [{"kind": "clear", "id": "a"}] and not d.f.any


def test_scrolled_out_of_its_list_it_goes_even_if_the_program_says_nothing():
    d = Desk()
    d.put()
    d.visible = False
    assert d.look(5) == [], "only a control that moved is asked about"
    d.button = (100.0, 20.0, 200.0, 50.0)
    assert [m["kind"] for m in d.look(HIDDEN)] == ["move", "clear"] and not d.f.any
    d.button, d.visible = BUTTON, True
    d.put()
    d.button = (100.0, 60.0, 200.0, 90.0)
    assert [m["kind"] for m in d.look(5)] == ["move"]


def test_the_same_control_grown_into_something_else_is_not_followed():
    d = Desk()
    d.put()
    d.button = (100.0, 100.0, 700.0, 500.0)
    assert d.look() == [{"kind": "clear", "id": "a"}]


def test_covered_by_another_window_it_goes_but_a_tooltip_covers_nothing():
    d = Desk()
    d.put()
    d.top = 9
    assert d.look(COVERED - 1) == []
    d.top = 7
    assert d.look(COVERED) == []
    d.top = 9
    assert {"kind": "clear", "id": "a"} in d.look(COVERED)


def test_without_a_control_it_goes_with_its_window():
    d = Desk()
    d.put(rect=(400, 300, 500, 350))
    d.win = (50.0, 20.0, 850.0, 620.0)
    assert d.look() == [{"kind": "move", "id": "a", "dx": 50.0, "dy": 20.0}]
    assert d.look(3) == [], "what is under it now is what it is compared with"
    d.win = None
    assert d.look() == [{"kind": "clear", "id": "a"}]


def test_without_a_control_a_scrolled_page_takes_it_off():
    d = Desk()
    d.put(rect=(400, 300, 500, 350))
    assert d.look(3) == []
    d.content = 200
    assert d.look() == [{"kind": "clear", "id": "a"}]


def test_over_a_video_it_stays_for_its_time():
    d = Desk()
    d.put(rect=(400, 300, 500, 350), life=5)
    for i in range(10):
        d.content = (i * 60) % 256
        assert d.look() == []
    d.now = 6.0
    d.look()
    assert not d.f.any


def test_a_note_goes_where_the_control_it_was_drawn_with_goes():
    d = Desk()
    group = d.f.group()
    d.put("ring", group=group)
    d.put("note", (400, 300, 500, 350), group=group, snap=False)
    d.content = 250  # the page under the note is another one after the scroll
    d.button = (100.0, 80.0, 200.0, 110.0)
    assert [(m["kind"], m["id"], m["dy"]) for m in d.look()] == [("move", "ring", -20.0), ("move", "note", -20.0)]
    d.button = None
    assert sorted(m["id"] for m in d.look() if m["kind"] == "clear") == ["note", "ring"]


def test_a_desktop_that_can_not_be_asked_leaves_the_time_to_end_it():
    sent: list = []
    f = Follower(sent.append, Eyes(), clock=lambda: 0.0, thread=False)
    m = Mark("a", BUTTON, 5.0)
    f.place([m])
    f.look()
    assert m.rect == BUTTON and not sent and f.any


def test_a_broken_question_never_keeps_a_drawing_from_being_made():
    def broken(*a):
        raise OSError("no")

    f = Follower(lambda m: None, Eyes(control=broken, window=lambda x, y: 1), clock=lambda: 0.0)
    m = Mark("a", BUTTON, 5.0)
    f.place([m])
    assert m.rect == BUTTON and f.any
    f.forget()


def _draw_with_guide(monkeypatch):
    from types import SimpleNamespace

    from alice.hud import client
    from alice.hud.guide_overlay import GuideOverlay, Target

    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda m: True)
    GuideOverlay(SimpleNamespace(config=None, state={}), bounds=lambda: (0, 0, 1000, 1000)).circle(Target(rect=(10, 10, 80, 60)))


def test_marks_of_a_test_take_no_pictures_of_the_screen(monkeypatch):
    """They did, on a thread that outlived the test, and the next test's fake screen saw them (tests/conftest.py)."""
    import time

    from alice.tools import imaging

    seen: list = []
    monkeypatch.setattr(imaging, "screen_capture", lambda: seen.append(1))
    _draw_with_guide(monkeypatch)
    time.sleep(0.3)
    assert not seen
