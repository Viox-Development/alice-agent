"""Ask before each step (#1560): with it on, every action that sends input waits for the user's Allow; Skip, no
answer or no one to ask leaves the step undone and says so."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import session as sess
from alice.app import live
from alice.app.server import AppUI, EventBus
from alice.modes import dry_run, step_confirm

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8") + (STATIC / "live-view.js").read_text(encoding="utf-8")


class UI:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask_confirm(self, summary, seconds, target=None):
        self.asked.append((summary, seconds, target))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def ctx_with(answer="now", mode="drive", on=True):
    ui = UI(answer) if answer is not None else None
    agent = SimpleNamespace(ui=ui)
    state = {"execution_mode": mode, "agent": agent}
    if on:
        state[step_confirm.STATE_KEY] = True
    return SimpleNamespace(state=state), ui


def test_off_asks_nothing():
    ctx, ui = ctx_with(on=False)
    assert step_confirm.gate(ctx, "computer", "click", target="Send") is None and ui.asked == []


def test_allow_goes_on_and_the_question_says_what_happens():
    ctx, ui = ctx_with("now")
    assert step_confirm.gate(ctx, "browser", "type", target="element 4", text="hello there") is None
    summary, seconds, target = ui.asked[0]
    assert summary == "type element 4 “hello there” (browser)"
    assert seconds == step_confirm.STEP_SECONDS and target == {"step": True}


@pytest.mark.parametrize("answer, why", [("cancel", "pressed Skip"), ("timeout", "did not answer in time"),
                                         (RuntimeError("x"), "pressed Skip")])
def test_skip_or_no_answer_leaves_the_step_undone(answer, why):
    ctx, _ui = ctx_with(answer)
    text = step_confirm.gate(ctx, "ui_act", "click", target="element 12")
    assert text.startswith("SKIPPED (ask before each step is on): click element 12 (ui_act) was not done")
    assert why in text


def test_no_one_to_ask_skips():
    ctx, _ui = ctx_with(None)
    assert "no one can allow it" in step_confirm.gate(ctx, "computer", "key", keys="ctrl+s")


@pytest.mark.parametrize("mode", ["guide", "dry_run"])
def test_modes_that_never_act_are_not_asked(mode):
    ctx, ui = ctx_with("cancel", mode=mode)
    assert step_confirm.gate(ctx, "computer", "click") is None and ui.asked == []


def test_looking_is_never_asked():
    ctx, ui = ctx_with("cancel")
    assert step_confirm.gate(ctx, "computer", "screenshot") is None and ui.asked == []


def test_every_acting_tool_asks_through_intercept():
    ctx, ui = ctx_with("cancel")
    assert dry_run.intercept(ctx, "browser", "click", target="element 3").startswith("SKIPPED")
    assert len(ui.asked) == 1


def test_a_dry_run_still_records_and_never_asks():
    ctx, ui = ctx_with("cancel", mode="dry_run")
    assert dry_run.intercept(ctx, "browser", "click", target="element 3").startswith("DRY RUN")
    assert ui.asked == []


def test_reflex_asks_before_each_step():
    from alice.reflex import agent as reflex

    ctx, ui = ctx_with("cancel")
    sa = SimpleNamespace(step_ctx=ctx)
    item = SimpleNamespace(label="Send")
    why = reflex._step_confirm(sa, "click", item, None)
    assert why.startswith("SKIPPED") and "click Send (reflex)" in why
    assert reflex._step_confirm(SimpleNamespace(step_ctx=None), "click", item, None) == ""


def test_the_bar_turns_it_on_for_lives_chat_and_keeps_it(monkeypatch):
    chat = SimpleNamespace(ctx=SimpleNamespace(state={}), busy=False, agent=SimpleNamespace(busy=False),
                           ui=SimpleNamespace(activity={}))
    events = []
    st = SimpleNamespace(cfg=SimpleNamespace(data={}), ctx=SimpleNamespace(state={}), agent=SimpleNamespace(busy=False),
                         live=chat, live_chat=lambda: chat, bus=SimpleNamespace(publish=events.append))
    snap = live.set_confirm_each(st, True)
    assert snap["confirm_each"] is True and chat.ctx.state[step_confirm.STATE_KEY] is True
    assert sess.load_meta()[sess.LIVE_SID]["confirm_each"] is True and events[-1]["confirm_each"] is True
    assert "confirm_each" not in st.ctx.state  # the chat in front is not touched
    live.set_confirm_each(st, False)
    assert not chat.ctx.state[step_confirm.STATE_KEY] and "confirm_each" not in sess.load_meta().get(sess.LIVE_SID, {})


def test_a_step_question_is_an_ordinary_one_not_a_danger():
    bus = EventBus()
    q = bus.subscribe()
    ui = AppUI(bus, "s1")
    out = []
    t = threading.Thread(target=lambda: out.append(ui.ask_confirm("click Send (reflex)", 1, {"step": True})))
    t.start()
    ev = q.get(timeout=2)
    assert ev["type"] == "permission" and ev["step"] is True and ev["risk"] == "normal"
    ui.answer(ev["id"], "y")
    t.join(3)
    assert out == ["now"]


def test_the_bar_offers_the_switch_and_asks_allow_or_skip():
    assert 'flip("/api/live/confirm", !live.confirmEach)' in JS and 'setAttribute("role", "switch")' in JS
    assert 'step ? _("Allow") : _("Confirm")' in JS and 'step ? _("Skip") : _("Cancel")' in JS
    assert "step: Boolean(ev.step)" in JS
