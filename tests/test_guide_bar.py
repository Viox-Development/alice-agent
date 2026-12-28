"""The step-by-step guide in ALICE Live's bar: its step, Next and Stop, and what counts as a step done (alice/modes/guide.py)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from alice.app import live
from alice.modes import guide
from alice.modes.guide import GuideSession, GuideStep
from alice.tools import groups, guidetool
from tests.fixtures.fixture_app import SEARCH_FIELD
from tests.test_guide_coaching import Window, session
from tests.test_live_page import page


def _item(label, value="", role="Text", ref=""):
    return NS(label=label, value=value, role=role, ref=ref)


def _screen(*items, focused=""):
    return NS(items=list(items), focused=focused)


SAVE = _item("Save", role="Button")


@pytest.mark.parametrize("now, done", [
    (_screen(SAVE, _item("12:01")), False),  # a clock
    (_screen(SAVE, _item("12:00"), _item("Save the file (Ctrl+S)", role="ToolTip")), False),
    (_screen(SAVE, _item("12:00"), focused="Search"), False),  # into another field
    (_screen(SAVE, _item("12:00"), focused="Save"), True),
    (_screen(SAVE, _item("12:00"), _item("Save as", role="Window")), True),
    (_screen(_item("12:00")), True),  # the button is gone
])
def test_only_what_the_user_did_ends_a_step(now, done):
    assert guide.is_done(GuideStep("Click Save", "Save"), now, _screen(SAVE, _item("12:00"))) is done


def test_a_number_the_step_is_about_counts():
    step = GuideStep("Set the volume", "Volume")
    before, after = (_screen(_item("Volume", v, "Slider", "vol")) for v in ("30", "40"))
    assert guide.is_done(step, after, before) and not guide.is_done(step, before, before)


def _chat(s):
    return NS(ctx=NS(state={guidetool.RUN_KEY: NS(session=s)}))


def test_the_bar_is_told_every_step_and_can_move_it():
    s, _app, _win, _ink = session()
    said = []
    ctx = NS(state={"publish": said.append, "session_id": "alice-live"})
    guidetool._tell_the_bar(ctx, s)
    s.start()
    chat = _chat(s)
    assert said[-1]["guide"] == live._guide_step(chat) == {
        "n": 1, "total": 3, "text": "Click the search box and type what you want to find", "wrong": ""}
    assert not live.guide_word(chat, "ne yapıyorsun") and s.index == 0
    assert live.guide_word(chat, "Tamam, yaptım.") or live.guide_word(chat, "yaptım")
    assert s.index == 1 and said[-1]["guide"]["n"] == 2
    assert live.guide_control(chat, "next") and live.guide_control(chat, "next")
    assert s.state == "finished" and said[-1] == {"type": "live", "guide": None, "guide_end": "finished"}
    assert not live.guide_control(chat, "next") and not live.guide_word(chat, "sonraki")  # "sonraki" is a song's again


def test_another_chats_guide_stays_out_of_the_bar():
    s, *_ = session()
    guidetool._tell_the_bar(NS(state={"publish": print, "session_id": "s1"}), s)
    assert s.on_change is None


def test_the_wrong_control_is_named():
    s, app, _win, _ink = session()
    s.start()
    s.next()
    app.set_text(SEARCH_FIELD, "x")
    s.check()
    assert s.snapshot()["wrong"]


def test_a_listener_that_fails_does_not_end_the_guide():
    s = GuideSession(Window(session()[1]), [GuideStep("a")])
    s.on_change = lambda: 1 / 0
    s.start()
    assert s.state == "showing"


def test_guide_mode_has_its_tools_at_hand(workdir):
    from tests.test_agent import make_agent

    agent, _, _ui = make_agent([], workdir)
    agent.profile = "live"
    assert not groups.GUIDE_PRELOAD & agent.preloaded()
    agent.ctx.state["execution_mode"] = "guide"
    assert groups.GUIDE_PRELOAD <= agent.preloaded()


def test_the_step_stands_in_the_card_with_next_and_stop(tmp_path):
    got = page(tmp_path, """
      const g = { n: 2, total: 3, text: "Click Save", wrong: "" };
      state.guide = g; send({ type: "live", guide: g });
      const shown = [$.guide.hidden, $.guideLead.textContent, $.guideText.textContent, $.card.hidden];
      await wait(20000); const stays = $.guide.hidden;
      send({ type: "live", guide: { ...g, wrong: "Clear" } }); const wrong = $.guideLead.textContent;
      $.guideNext.click(); $.guideStop.click(); await wait(20);
      state.guide = null; send({ type: "live", guide: null, guide_end: "finished" });
      out({ shown, stays, wrong, sent: posts.filter((p) => p[0] === "/api/live/guide").map((p) => p[1]), gone: $.guide.hidden, line: line() });""")
    assert got == {"shown": [False, "Step 2 of 3", "Click Save", False], "stays": False, "wrong": "That was “Clear”. Step 2 of 3",
                   "sent": [{"action": "next"}, {"action": "stop"}], "gone": True, "line": "That was the last step"}
