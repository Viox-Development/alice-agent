"""A step at the point a live model gives (alice/tools/pointed.py): the right thing is clicked although its name is in
another language or the point is a little off, keys and text are sent without a search, and "it did nothing" is said."""

from __future__ import annotations

import pytest

from alice.agent import CLICK_DONE
from alice.tools import hands, pointed
from alice.tools.base import ToolError
from alice.tools.meta import Reflex
from alice.voice import deeds
from tests.test_hands import desk  # noqa: F401

# `desk`: a monitor of 1000x500 whose left edge is at x = -1000


@pytest.fixture
def screen(desk, monkeypatch):  # noqa: F811
    """What Windows says is where, and a screen that changes with a click unless `desk.dead`."""
    desk.things = []  # (name, role, rectangle)
    desk.dead = False
    desk.ctx.state["close_looks"] = []

    def under(x, y, up=4):
        return [t for t in desk.things if t[2][0] <= x < t[2][2] and t[2][1] <= y < t[2][3]]

    monkeypatch.setattr(pointed, "under", under)
    monkeypatch.setattr(pointed, "picture", lambda monitor: None)
    monkeypatch.setattr(pointed, "what_changed", lambda *a: not desk.dead)
    monkeypatch.setattr(pointed, "HOVER", 0)
    desk.clicks = lambda: [c[1:3] for c in desk.pg.calls if c[0] == "click"]
    desk.reflex = lambda **kw: Reflex().run(desk.ctx, **kw).text
    return desk


def test_the_thing_with_that_name_is_clicked_and_the_job_is_done(screen):
    screen.things = [("Kaydet", "Button", (-520, 230, -460, 260))]
    text = screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and CLICK_DONE in text and "'Kaydet' (Button)" in text


def test_a_little_beside_it_the_one_named_is_clicked_and_not_its_neighbour(screen):
    screen.things = [("Kaydet", "Button", (-560, 230, -512, 260)), ("Vazgeç", "Button", (-510, 230, -460, 260))]
    screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 495])
    x, y = screen.clicks()[0]
    assert -560 <= x < -512 and 230 <= y < 260


def test_a_name_in_another_language_does_not_stop_it_and_is_told(screen):
    screen.things = [("Black", "Button", (-520, 230, -460, 260))]
    screen.reflex(goal='"Siyah" rengini seç', at=[500, 500])  # looked at first (test_live_tells_the_truth.py)
    text = screen.reflex(goal='"Siyah" rengini seç', at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and "'Black' (Button)" in text and CLICK_DONE not in text and not deeds.failed(text)


def test_on_a_canvas_or_in_a_game_the_point_is_all_there_is(screen):
    text = screen.reflex(goal="kırmızı karta tıkla", at=[500, 500])
    assert screen.clicks() == [(-500, 250)] and "RESULT" in text


def test_a_click_that_changed_nothing_is_no_success(screen):
    screen.things, screen.dead = [("Kaydet", "Button", (-520, 230, -460, 260))], True
    text = screen.reflex(goal='"Kaydet" düğmesine tıkla', at=[500, 500])
    assert hands.NOT_SEEN in text and CLICK_DONE not in text and deeds.failed(text)


def test_a_window_is_never_closed_by_mistake(screen):
    screen.things = [("Close", "Button", (-20, 0, 0, 20))]
    with pytest.raises(ToolError, match="NOT DONE"):
        screen.reflex(goal='"Ayarlar" düğmesine tıkla', at=[10, 995])
    assert not screen.clicks()


def test_keys_are_pressed_and_not_looked_for(screen):
    """"press down arrow key" was given to a decision model that read the whole window: 14 s."""
    screen.reflex(goal="aşağı ok tuşuna bas", keys=["down", "left"])
    assert [k[0] for k in screen.keys] == ["down", "left"] and not screen.clicks()


def test_a_field_is_clicked_emptied_and_typed_into(screen):
    screen.things = [("Ara", "Edit", (-520, 230, -460, 260))]
    text = screen.reflex(goal='"Ara" kutusuna yaz', at=[500, 500], press_first=["ctrl+a"], text="lofi", keys=["enter"])
    assert screen.clicks() and [k[0] for k in screen.keys] == ["ctrl+a", "enter"] and screen.typed == ["lofi"]
    assert "Only this was done" in text


@pytest.mark.parametrize("at, spot", [([500, 500], (-500, 250)), ("[500, 500]", (-500, 250)), ([[500, 500]], (-500, 250)), ([400, 400, 600, 600], (-500, 250))])
def test_the_point_as_models_write_it(screen, at, spot):
    screen.reflex(goal="ona tıkla", at=at)
    assert screen.clicks() == [spot]


@pytest.mark.parametrize("at", [[500], ["a", 1], [500, 1920], "orada"])
def test_a_point_that_is_none_is_refused(screen, at):
    with pytest.raises(ToolError, match=r"\[y, x\]"):
        screen.reflex(goal="ona tıkla", at=at)
    assert not screen.pg.calls


@pytest.mark.parametrize("goal, do", [("ona çift tıkla", 2), ("double-click it", 2), ("ona tıkla", 1)])
def test_twice_when_it_is_said(screen, goal, do):
    screen.reflex(goal=goal, at=[500, 500])
    assert [c[3] for c in screen.pg.calls if c[0] == "click"] == [do]


def test_a_live_model_that_gives_no_point_is_asked_for_one_and_no_other_model_is(screen, monkeypatch):
    """The decision engine on the network took 7 to 38 s for a click the live model could have pointed at."""
    from alice.reflex import agent as reflex_agent
    from alice.reflex.loop import ReflexResult

    seen = []

    def run(self, goal, *a, **kw):
        seen.append(self.rules_only)
        return ReflexResult("needs_help", 0, "not found") if self.rules_only else pytest.fail("a model was asked")

    monkeypatch.setattr(reflex_agent.ScreenAgent, "run", run)
    screen.ctx.decider = screen.ctx.router = object()
    text = screen.reflex(goal='"Siyah" rengini seç')
    assert seen == [True] and "at=[y, x]" in text and deeds.failed(text)


@pytest.mark.parametrize("moved, closes", [(True, True), (False, False), (None, True)])
def test_a_scroll_that_moved_nothing_does_not_end_with_done(screen, monkeypatch, moved, closes):
    from alice.reflex import instant
    from alice.tools import meta

    monkeypatch.setattr(meta, "_run_plain", lambda ctx, plan, *a: instant.InstantResult("acted", "scrolled down", plan))
    monkeypatch.setattr(pointed, "watch_for_it", lambda: lambda: moved)
    text = screen.reflex(goal="aşağı kaydır")
    assert bool(instant.closing_words(text)) is closes and deeds.failed(text) is not closes
