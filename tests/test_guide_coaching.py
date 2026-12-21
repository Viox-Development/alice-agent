"""Guide coaching loop (alice/modes/guide.py, issue #1368): show a step, notice the user did it, show the next one,
with zero input from ALICE."""

from __future__ import annotations

import threading
import time

import pytest

from alice.modes import guide
from alice.modes.guide import GuideSession, GuideStep, ReadOnlyObserver
from alice.modes.policy import ModeRefusalError
from tests.conftest import make_config
from tests.fixtures.fixture_app import (CLEAR_BUTTON, RESULT_LABEL, SEARCH_BUTTON, SEARCH_FIELD, FixtureApp,
                                        FixtureObserver)

TUTORIAL = [
    GuideStep("Click the search box and type what you want to find", SEARCH_FIELD, {"value": ""}),
    GuideStep("Click Search", SEARCH_BUTTON, {"shows": "Results for"}),
    GuideStep("Click Clear to start over", CLEAR_BUTTON),
]


class Ink:
    """Stands in for the HUD: what is drawn now."""

    def __init__(self):
        self.now: tuple[int, str] | None = None
        self.draws: list[tuple[int, str, tuple | None]] = []
        self.clears = 0

    def draw(self, n, total, step, box):
        self.now = (n, step.target)
        self.draws.append((n, step.target, box))

    def clear(self):
        self.now = None
        self.clears += 1


class Window(FixtureObserver):
    """The FixtureApp on a 1000x800 window at (100, 50), so steps get a box in screen pixels."""

    def __init__(self, app):
        super().__init__(app)
        self._rect = (100, 50, 1000, 800)
        self.inputs = 0

    def act(self, *a, **kw):  # anything ALICE sends would come through here
        self.inputs += 1
        super().act(*a, **kw)


def session(app=None, steps=TUTORIAL, **kw):
    app = app or FixtureApp()
    win = Window(app)
    ink = Ink()
    s = GuideSession(win, list(steps), draw=ink.draw, clear=ink.clear, **kw)
    return s, app, win, ink


def test_a_three_step_tutorial_advances_on_the_users_own_actions():
    s, app, win, ink = session()
    s.start()
    assert ink.now == (1, SEARCH_FIELD)
    n, target, box = ink.draws[0]
    # the search field's box in screen pixels: window (100, 50) + fractions (0.05, 0.05, 0.60, 0.10) of 1000x800
    assert box == pytest.approx((150, 90, 700, 130))
    assert s.check() and ink.now == (1, SEARCH_FIELD)  # nothing done yet: step 1 stays
    app.click(SEARCH_FIELD)  # the user clicks the field: focus only, the step asks for text in it
    assert s.check() and s.index == 0
    app.set_text(SEARCH_FIELD, "logs")
    assert s.check() and ink.now == (2, SEARCH_BUTTON)
    app.click(SEARCH_BUTTON)
    assert s.check() and ink.now == (3, CLEAR_BUTTON)
    assert "Results for 'logs'" in app.result
    app.click(CLEAR_BUTTON)
    assert not s.check()
    assert s.state == "finished" and ink.now is None  # the last step's ink is gone too
    assert [e.kind for e in s.events] == ["shown", "done", "shown", "done", "shown", "done", "finished"]
    # every input the app saw came from the user: ALICE sent none
    assert win.inputs == 0
    assert [kind for kind, _, _ in app.events] == ["click", "set_text", "click", "click"]


def test_the_session_can_only_read_the_screen():
    s, app, win, ink = session()
    assert isinstance(s.obs, ReadOnlyObserver)
    with pytest.raises(ModeRefusalError):
        s.obs.act("click", None)
    with pytest.raises(ModeRefusalError):
        s.obs.click_at(0.5, 0.5)
    assert win.inputs == 0 and app.events == []


def test_another_control_is_explained_and_the_step_shown_again():
    said: list[str] = []
    s, app, win, ink = session(speak=said.append)
    s.start()
    app.set_text(SEARCH_FIELD, "logs")
    s.check()
    assert ink.now == (2, SEARCH_BUTTON)
    drawn = len(ink.draws)
    app.click(CLEAR_BUTTON)  # the wrong button: the field and the result change, the step is not done
    assert s.check() and s.index == 1
    assert [e.kind for e in s.events][-1] == "wrong"
    assert len(ink.draws) == drawn + 1 and ink.now == (2, SEARCH_BUTTON)  # re-anchored on the right control
    assert said[-1].startswith("That was ") and "Click Search" in said[-1]
    s.check()  # the same change is not explained twice
    assert [e.kind for e in s.events].count("wrong") == 1


def test_next_skips_a_step_and_stop_clears_everything():
    s, app, win, ink = session()
    s.start()
    s.next()
    assert ink.now == (2, SEARCH_BUTTON) and s.events[-2].kind == "skipped"
    s.stop("Stop Guide")
    assert s.state == "stopped" and ink.now is None and not s.check()
    s.next()  # nothing moves after a stop
    assert s.index == 1 and win.inputs == 0


def test_double_esc_ends_every_running_guide(monkeypatch):
    from alice.safety import killswitch

    ks = killswitch.KillSwitch()
    monkeypatch.setattr(killswitch, "global_kill_switch", ks)
    monkeypatch.setattr(killswitch, "release_all_held", lambda: [])
    monkeypatch.setattr(guide, "_kill_hooked", False)
    s, app, win, ink = session()
    s.start()
    ks.notify_esc(t=10.0)
    assert s.state == "showing"  # one Esc does nothing
    ks.notify_esc(t=10.4)
    assert s.state == "stopped" and ink.now is None and s.events[-1].text == "double Esc"


def test_the_user_finishing_a_step_is_seen_within_half_a_second():
    s, app, win, ink = session(poll=0.05)
    t = threading.Thread(target=s.run, kwargs={"timeout": 20}, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 5
        while s.state != "showing" and time.monotonic() < deadline:
            time.sleep(0.01)
        acted = time.monotonic()
        app.set_text(SEARCH_FIELD, "logs")
        while s.index == 0 and time.monotonic() < deadline:
            time.sleep(0.005)
        seen = next(e.at for e in s.events if e.kind == "done")
        assert seen - acted <= 0.5
        assert ink.now == (2, SEARCH_BUTTON)
    finally:
        s.stop()
        t.join(5)
    assert win.inputs == 0


def test_a_step_without_until_is_done_when_the_screen_changes():
    s, app, win, ink = session(steps=[GuideStep("Pick a row", "row-1")])
    s.start()
    assert s.check()
    app.click("row-1")
    assert not s.check() and s.state == "finished"


def test_a_guide_that_runs_too_long_stops_by_itself():
    now = [0.0]
    s, app, win, ink = session(clock=lambda: now[0], poll=0.0)
    s.start()
    look = s.check

    def tick():
        now[0] += 400
        return look()

    s.check = tick  # type: ignore[method-assign]
    assert s.run(timeout=600) == "stopped" and ink.now is None


def test_a_target_is_found_by_its_label_too():
    app = FixtureApp()
    screen = FixtureObserver(app).screen()
    assert guide.find(screen, "Clear").ref == CLEAR_BUTTON
    assert guide.find(screen, RESULT_LABEL).ref == RESULT_LABEL
    assert guide.find(screen, "nothing like this") is None and guide.find(screen, "") is None


# ---------------------------------------------------------------------------------------------- the guide tool
def test_the_guide_tool_runs_steps_in_the_background_in_guide_mode(monkeypatch, tmp_path):
    from alice.hud import client
    from alice.modes.policy import current_mode
    from alice.reflex import observers
    from alice.tools import guidetool
    from alice.tools.base import ToolContext

    app = FixtureApp()
    made = []

    class Fake(Window):
        def __init__(self, ctx, title=None, goal="", **kw):
            super().__init__(app)
            made.append(ctx)

    monkeypatch.setattr(observers, "DesktopObserver", Fake)
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(guide, "POLL", 0.02)
    monkeypatch.setattr(guide, "hud_drawer", lambda ctx=None: (lambda *a: None, lambda: None))
    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    tool = guidetool.Guide()
    res = tool.run(ctx, action="steps", steps=[
        {"text": "Type what to find", "target": "Search", "until": {"value": ""}},
        {"text": "Click Search", "target": SEARCH_BUTTON, "until": {"shows": "Results for", "x": "ignored"}}])
    assert not res.is_error and "2 steps" in res.text
    assert current_mode(made[0]) == "guide" and current_mode(ctx) == "drive"  # only the guide's reads are in Guide mode
    run = ctx.state[guidetool.RUN_KEY]
    assert run.steps[1].until == {"shows": "Results for"}
    app.set_text(SEARCH_FIELD, "x")
    deadline = time.monotonic() + 5
    while run.session.index == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert "now step 2: Click Search" in tool.run(ctx, action="status").text
    assert "guide stopped" in tool.run(ctx, action="stop").text
    run.thread.join(5)
    assert not run.thread.is_alive()
    from alice.tools.base import ToolError

    with pytest.raises(ToolError):
        tool.run(ctx, action="steps", steps=[{"text": " "}])


def test_the_guide_tool_without_a_guide_or_a_hud(tmp_path, monkeypatch):
    from alice.hud import client
    from alice.tools import guidetool
    from alice.tools.base import ToolContext

    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    assert guidetool.Guide().run(ctx, action="status").is_error
    assert not guidetool.Guide().run(ctx, action="stop").is_error
    monkeypatch.setattr(client, "active", False)
    assert guidetool.Guide().run(ctx, action="steps", steps=[{"text": "x"}]).is_error
