"""Post-action verification contract (#1362): every mutating action ends up verified / unverified / failed, and the
reflex never reports "done" on top of an action that was not confirmed (no false-done)."""

from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from alice.decider import Answer, Decision, _validate
from alice.reflex.agent import ScreenAgent
from alice.reflex.loop import ReflexLoop
from alice.reflex.observers import DesktopObserver, Element, Observation
from alice.reflex.perceive import Item, Screen
from alice.reflex.verify import (
    failed,
    is_mutating,
    needs_gate,
    outcome_line,
    unverified,
    verified,
    verify_action_outcome,
    verify_change,
    verify_text,
    verify_visual,
)
from alice.tools import computer, desktop


# ============================================================================================ the contract itself
def test_action_kinds_that_must_be_verified_before_done():
    for a in ("click", "double_click", "type_text", "type_keys", "press_key", "hold_key", "drag", "click_at", "set_text",
              "fill", "submit", "toggle", "select", "key"):
        assert is_mutating(a) and needs_gate(a), a
    # custom browser tool names (click_3, type_2) are mutating too
    assert needs_gate("click_3") and needs_gate("type_2")
    # moving the view is not state to confirm: reaching the bottom of a page is still "done"
    for a in ("scroll", "scroll_down", "scroll_up", "wait", "done", ""):
        assert not is_mutating(a) and not needs_gate(a), a
    assert is_mutating("press_enter") and not needs_gate("press_enter")
    assert is_mutating("back") and not needs_gate("back")


def test_outcome_shape_and_line():
    ok = verified("click", "the screen changed after click")
    bad = unverified("click", "the screen did not change after click")
    oops = failed("type_text", "type_text raised: boom")
    assert ok.verified and not ok.unverified and not ok.failed and ok.note() == ""
    assert bad.unverified and bad.note() == "unverified: the screen did not change after click"
    assert oops.failed and oops.to_dict() == {"status": "failed", "evidence": "type_text raised: boom",
                                               "action": "type_text"}
    # evidence always says something
    assert verified("click", "").evidence == "click took effect"
    assert unverified("click", "").evidence == "click could not be confirmed"
    assert failed("click", "").evidence == "click failed"
    assert outcome_line(None) == "" and outcome_line(ok) == ""
    assert outcome_line(bad) == "(unverified) the screen did not change after click"
    assert outcome_line(oops) == "(failed) type_text raised: boom"
    assert {ok.status, bad.status, oops.status} == {"verified", "unverified", "failed"}


def test_verify_text_replace_mode():
    assert verify_text("set_text", expected="Ankara", read_back="  Ankara ").verified
    empty = verify_text("set_text", expected="Ankara", read_back="", field="[2] Edit 'Ara'")
    assert empty.unverified and "of [2] Edit 'Ara'" in empty.evidence and "is empty after set_text" in empty.evidence
    other = verify_text("set_text", expected="Ankara", read_back="İzmir")
    assert other.unverified and "shows 'İzmir'" in other.evidence and "expected 'Ankara'" in other.evidence
    blind = verify_text("set_text", expected="Ankara", read_back=None)
    assert blind.unverified and "could not read back the value" in blind.evidence
    boom = verify_text("set_text", expected="x", read_back="x", error=RuntimeError("pencere gitti"))
    assert boom.failed and "set_text raised: pencere gitti" in boom.evidence
    # a long value is cut short, not dumped into the log
    long = verify_text("set_text", expected="a" * 200, read_back="b" * 200)
    assert long.unverified and "..." in long.evidence and len(long.evidence) < 200


def test_verify_text_insert_mode_needs_the_text_to_actually_land():
    assert verify_text("type", expected="Ankara", read_back="Ankara", before="", mode="insert").verified
    assert verify_text("type", expected="Ankara", read_back="İzmir Ankara", before="İzmir", mode="insert").verified
    same = verify_text("type", expected="Ankara", read_back="C:\\Windows", before="C:\\Windows", mode="insert")
    assert same.unverified and "did not change after type" in same.evidence
    dropped = verify_text("type", expected="Ankara", read_back="", before=None, mode="insert")
    assert dropped.unverified and "is empty after type" in dropped.evidence and "did not land" in dropped.evidence
    unchanged_empty = verify_text("type", expected="Ankara", read_back="", before="", mode="insert")
    assert unchanged_empty.unverified and "did not change after type" in unchanged_empty.evidence
    wrong = verify_text("type", expected="Ankara", read_back="Ank", before="", mode="insert")
    assert wrong.unverified and "not found in the field" in wrong.evidence
    # expected given, before unknown: the text being there is enough
    assert verify_text("type", expected="Ankara", read_back="Ankara", mode="insert").verified
    # empty text that changed the field is still a change
    assert verify_text("type", expected="", read_back="x", before="y", mode="insert").verified
    assert verify_text("type", expected="", read_back="y", before="y", mode="insert").unverified


def test_verify_change_and_verify_visual():
    up = verify_change("click", before=("enabled", "True"), after=("enabled", "False"), what="state of [5] Button")
    assert up.verified and "changed after click" in up.evidence and "->" in up.evidence
    still = verify_change("click", before="https://x/a", after="https://x/a", what="page URL")
    assert still.unverified and "page URL did not change after click" in still.evidence
    assert verify_change("click", before=None, after="x").unverified
    assert verify_change("click", before="x", after="x", error="boom").failed

    a = Image.new("RGB", (16, 16), "black")
    b = Image.new("RGB", (16, 16), "white")
    assert verify_visual("click", a, b).verified
    assert verify_visual("click", a, a.copy()).unverified
    assert verify_visual("click", changed=True).verified
    assert verify_visual("click", changed=False).unverified
    nothing = verify_visual("click")
    assert nothing.unverified and "no screen capture before and after click" in nothing.evidence
    broken = verify_visual("click", before="not-an-image", after=b)
    assert broken.unverified and "could not compare the screen" in broken.evidence
    assert verify_visual("click", changed=True, error=RuntimeError("ekran yok")).failed


def test_verify_action_outcome_picks_the_strongest_evidence():
    assert verify_action_outcome("click", error="boom").failed
    # read-back beats pixels: a value that is readable is judged on its value
    t = verify_action_outcome("set_text", expected="42", read_back="42", visual_changed=False)
    assert t.verified
    t = verify_action_outcome("type_text", expected="42", read_back="", mode="insert")
    assert t.unverified and "is empty after type_text" in t.evidence
    c = verify_action_outcome("click", before="https://x/a", after="https://x/b")
    assert c.verified and "page URL changed" not in c.evidence  # 'state' is the default
    # read-back in replace mode only takes a string 'before' as irrelevant; before/after snapshots win otherwise
    i = verify_action_outcome("click", before=(1, "a"), after=(1, "b"))
    assert i.verified
    assert verify_action_outcome("click", visual=(Image.new("RGB", (8, 8), "black"), Image.new("RGB", (8, 8), "white"))).verified
    assert verify_action_outcome("click", visual=True).verified
    assert verify_action_outcome("click", visual=(Image.new("RGB", (8, 8), "black"), Image.new("RGB", (8, 8), "black"))).unverified
    assert verify_action_outcome("click", visual_changed=True).verified
    # a bool 'visual' is the caller's own comparison: it wins over a stray visual_changed
    assert verify_action_outcome("click", visual=False, visual_changed=True).unverified
    none = verify_action_outcome("click")
    assert none.unverified and "no observable state was checked after click" in none.evidence


# ============================================================================================ ReflexLoop (browser)
class SilentObserver:
    """A browser whose page ignores what is sent: typing leaves the field empty and 'Gönder' navigates nowhere."""

    kind = "fake"

    def __init__(self, lands=False, navigates=False, outcome=None):
        self.lands, self.navigates, self.outcome = lands, navigates, outcome
        self.page = "form"
        self.values: dict[int, str] = {}
        self.actions: list[tuple] = []
        self.last_outcome = None

    def observe(self):
        if self.page == "sent":
            return Observation("sent", "https://x/sent", [Element(9, "h1", "Mesaj gönderildi", False)])
        return Observation(self.page, "https://x/form",
                           [Element(1, "input[search]", "Ara", True, self.values.get(1, ""), True),
                            Element(2, "button", "Gönder", False), Element(3, "a", "Haberler", False)])

    def click(self, element_id):
        self.actions.append(("click", element_id))
        self._outcome("click")
        if element_id == 2 and self.navigates:
            self.page = "sent"

    def type(self, element_id, text, submit):
        self.actions.append(("type", element_id, text))
        self._outcome("type_text")
        if self.lands:
            self.values[element_id] = text
        if submit and self.navigates and self.values.get(element_id) == text:
            self.page = "sent"

    def _outcome(self, action):
        self.last_outcome = self.outcome(action) if callable(self.outcome) else None

    def press_enter(self):
        self.actions.append(("enter",))
        self.last_outcome = None

    def scroll(self, down):
        self.actions.append(("scroll", down))

    def back(self):
        self.actions.append(("back",))


class ScriptedDecider:
    names = ["fake"]

    def __init__(self, picks):
        self.picks = list(picks)
        self.states = []

    def decide(self, state, questions):
        self.states.append((state, questions))
        label, conf, done = self.picks.pop(0)
        assert label in questions["next"].criteria, f"{label} not in the choices"
        return Decision({"next": Answer("choice", label, conf), "done": Answer("noul", done, 1.0)}, "fake", 0.01)


GOAL = "ara kutusuna hello yaz ve Gönder'e bas"
INPUTS = {"ara": "hello"}


def test_loop_does_not_say_done_when_the_typed_text_never_landed():
    obs = SilentObserver()  # field stays empty, the button does nothing
    dec = ScriptedDecider([("type_1", 0.9, 0.0), ("click_2", 0.9, 0.0), ("done", 0.9, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run(GOAL, inputs=INPUTS)
    assert res.status == "unverified", res.reason
    assert "not confirmed (unverified)" in res.reason and "click_2" in res.reason
    assert obs.actions == [("type", 1, "hello"), ("click", 2)]
    assert any("(unverified)" in line and "the screen did not change" in line for line in res.log)


def test_loop_says_done_when_the_actions_do_take_effect():
    obs = SilentObserver(lands=True, navigates=True)
    dec = ScriptedDecider([("type_1", 0.9, 0.0), ("click_2", 0.9, 0.0), ("done", 0.9, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run(GOAL, inputs=INPUTS)
    assert res.status == "done", res.reason
    assert obs.page == "sent"
    assert not any("(unverified)" in line or "(failed)" in line for line in res.log)


def test_loop_checks_the_last_action_even_if_the_typing_was_verified():
    obs = SilentObserver(lands=True, navigates=False)  # typing lands, 'Gönder' does nothing
    dec = ScriptedDecider([("type_1", 0.9, 0.0), ("click_2", 0.9, 0.0), ("done", 0.9, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run(GOAL, inputs=INPUTS)
    assert res.status == "unverified"
    assert "click_2" in res.reason and "the screen did not change after click_2" in res.reason


def test_loop_trusts_an_observer_read_back_over_a_still_screen():
    obs = SilentObserver(outcome=lambda a: verify_text("type_text", expected="hello", read_back="hello",
                                                        field="[1] input[search]"))
    dec = ScriptedDecider([("type_1", 0.9, 0.0), ("done", 0.95, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run(GOAL, inputs=INPUTS)
    assert res.status == "done", res.reason


def test_loop_reports_the_read_back_reason_when_the_value_is_empty():
    obs = SilentObserver(outcome=lambda a: verify_text("type_text", expected="hello", read_back="", field="[1] Ara"))
    dec = ScriptedDecider([("type_1", 0.9, 0.0), ("done", 0.95, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run(GOAL, inputs=INPUTS)
    assert res.status == "unverified"
    assert "is empty after type_text" in res.reason and "the screen did not change" in res.reason


def test_loop_reports_failed_separately():
    obs = SilentObserver(outcome=lambda a: failed("click", "the button vanished"))
    dec = ScriptedDecider([("click_2", 0.9, 0.0), ("done", 0.95, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run(GOAL, inputs=INPUTS)
    assert res.status == "failed" and "not confirmed (failed)" in res.reason and "the button vanished" in res.reason


def test_loop_done_without_any_mutating_action_is_not_gated():
    obs = SilentObserver()
    dec = ScriptedDecider([("done", 0.95, 0.95)])
    res = ReflexLoop(obs, dec, settle=0).run("sayfada ne var", inputs=None)
    assert res.status == "done"


# ============================================================================================ ScreenAgent (desktop)
class Brain:
    """A fake Jev that answers, step by step, with what to reply at each step."""

    supports_images = False
    names = ["fake"]

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = []

    def decide(self, state, questions, images=None):
        _validate(questions)
        self.calls.append((state, questions, images))
        s = self.steps.pop(0)

        def key_of(label):
            return next((k for k, v in questions["item"].criteria.items() if f"'{label}'" in v), "i1")

        ans = {"action": Answer("choice", s.get("action", "click"), s.get("conf", 0.9)),
               "done": Answer("noul", s.get("done", 0.05), 0.9), "missing": Answer("noul", s.get("missing", 0.05), 0.9),
               "key": Answer("choice", s.get("key", "enter"), 0.9)}
        if "item" in questions:
            ans["item"] = Answer("choice", key_of(s.get("item", "")), 0.9)
            ans["drop"] = Answer("choice", key_of(s.get("drop", "")), 0.9)
        if "field" in questions:
            ans["field"] = Answer("choice", key_of(s.get("field", s.get("item", ""))), 0.9)
        if "target_visible" in questions:
            ans["target_visible"] = Answer("noul", s.get("visible", 0.1), 0.9)
        return Decision(ans, "fake", 0.01)


class SilentApp:
    """A desktop app whose UIA controls accept what is sent and ignore it: the field stays empty and 'Tara' does
    nothing (the 'PostMessage accepted, nothing changed' case of #1362)."""

    def __init__(self, lands=False, sends=False):
        self.lands, self.sends = lands, sends
        self.page = "form"
        self.typed = ""
        self.sent_text = ""
        self.acts: list[tuple] = []
        self.last_outcome = None

    def screen(self, goal=""):
        if self.page == "sent":
            return Screen("Uygulama", "desktop", [Item("i1", "ax", "Text", "Mesaj gönderildi", (0.1, 0.1, 0.5, 0.2))])
        shown = self.typed if self.lands else ""
        return Screen("Uygulama", "desktop", [
            Item("i1", "ax", "Edit", "Ara", (0.1, 0.1, 0.6, 0.15), shown, editable=True, ref=1),
            Item("i2", "ax", "Button", "Tara", (0.7, 0.9, 0.8, 0.95), ref=2)])

    def act(self, action, item=None, text="", keys="", drop=None):
        self.acts.append((action, item.label if item else None, text))
        if action == "type_text" and self.lands:
            self.typed = text
        if action == "click" and self.sends and item is not None and item.label == "Tara":
            self.sent_text = self.typed
            self.page = "sent"


AGENT_GOAL = "ara kutusuna hello yaz ve Tara'e bas"
AGENT_STEPS = [{"action": "type_text", "item": "Ara"}, {"action": "click", "item": "Tara"}, {"done": 0.95}]


def test_screen_agent_never_says_done_after_an_action_the_screen_ignored():
    app = SilentApp()
    res = ScreenAgent(app, Brain(AGENT_STEPS), settle=0).run(AGENT_GOAL, inputs={"ara": "hello"})
    assert res.status == "unverified", res.reason
    assert "not confirmed (unverified)" in res.reason and "clicked Button 'Tara'" in res.reason
    assert app.acts == [("type_text", "Ara", "hello"), ("click", "Tara", "")]
    assert any("(unverified)" in line for line in res.log)


def test_screen_agent_says_done_when_the_screen_really_changed():
    app = SilentApp(lands=True, sends=True)
    res = ScreenAgent(app, Brain(AGENT_STEPS), settle=0).run(AGENT_GOAL, inputs={"ara": "hello"})
    assert res.status == "done", res.reason
    assert app.sent_text == "hello"
    assert not any("(unverified)" in line or "(failed)" in line for line in res.log)


def test_screen_agent_same_ignored_click_twice_needs_help_with_the_verdict():
    app = SilentApp()
    steps = [{"action": "click", "item": "Tara"}, {"action": "click", "item": "Tara"}, {"done": 0.95}]
    res = ScreenAgent(app, Brain(steps), settle=0).run("aramayı başlat, sonuçlara bak")
    assert res.status == "needs_help", res.reason
    assert "didn't change the screen twice" in res.reason and "(unverified: the screen did not change" in res.reason
    assert app.acts == [("click", "Tara", ""), ("click", "Tara", "")]


def test_screen_agent_uses_the_observer_read_back_instead_of_the_pixels():
    class ReadBack(SilentApp):
        """The screen stays still (no pixels to compare) but the observer could read the value back."""

        def act(self, action, item=None, text="", keys="", drop=None):
            super().act(action, item, text, keys, drop)
            if action == "type_text":
                self.last_outcome = verify_text("type_text", expected=text, read_back=text, field="[1] Edit 'Ara'")

    app = ReadBack()
    steps = [{"action": "type_text", "item": "Ara"}, {"done": 0.95}]
    res = ScreenAgent(app, Brain(steps), settle=0).run(AGENT_GOAL, inputs={"ara": "hello"})
    assert res.status == "done", res.reason

    class EmptyReadBack(SilentApp):
        def act(self, action, item=None, text="", keys="", drop=None):
            super().act(action, item, text, keys, drop)
            if action == "type_text":
                self.last_outcome = verify_text("type_text", expected=text, read_back="", field="[1] Edit 'Ara'")

    app = EmptyReadBack()
    res = ScreenAgent(app, Brain(steps), settle=0).run(AGENT_GOAL, inputs={"ara": "hello"})
    assert res.status == "unverified", res.reason
    assert "is empty after type_text" in res.reason and "the screen did not change" in res.reason


# ============================================================================================ DesktopObserver + ui_act
class SilentButton:
    """UIA button whose invoke() is accepted and does nothing; only is_enabled is readable."""

    def __init__(self, flips=False):
        self.flips, self.invoked, self.only_enabled = flips, 0, True

    def invoke(self):
        self.invoked += 1
        if self.flips:
            self.only_enabled = not self.only_enabled

    def is_enabled(self):
        return self.only_enabled


class SilentEdit:
    def __init__(self, readable=True, stores=False):
        self.readable, self.stores, self._v, self.set_values = readable, stores, "", []
        self.clicks, self.focus = 0, 0

    def set_edit_text(self, text):
        self.set_values.append(text)
        if self.stores:
            self._v = text

    def get_value(self):
        return self._v if self.readable else None

    def click_input(self):
        self.clicks += 1

    def set_focus(self):
        self.focus += 1


def _desk(monkeypatch):
    monkeypatch.setattr(desktop, "time", SimpleNamespace(sleep=lambda s: None))
    monkeypatch.setattr(desktop, "_foreground_signature", lambda: (7, "Uygulama", "Uygulama"))
    monkeypatch.setattr(desktop, "SET_TEXT_SETTLE", 0.0)


def _ctx():
    from alice.tools.base import ToolContext

    ctx = ToolContext.__new__(ToolContext)
    ctx.state = {}
    return ctx


def test_ui_act_marks_an_ignored_click_unverified_and_keeps_the_plain_line_for_a_real_one(monkeypatch):
    _desk(monkeypatch)
    ctx = _ctx()
    silent = SilentButton()
    ctx.state["ui_elems"], ctx.state["ui_items"] = {5: silent}, {5: {"role": "Button", "name": "Tara"}}
    out = desktop.ui_act(ctx, 5, "click")
    assert silent.invoked == 1
    assert out.splitlines()[0] == "click -> [5] Button 'Tara'"
    assert out.splitlines()[1].startswith("(unverified) no window, state or selection change was observed")
    assert ctx.state["last_outcome"].status == "unverified"

    ctx.state["ui_elems"] = {5: SilentButton(flips=True)}
    out = desktop.ui_act(ctx, 5, "click")
    assert out == "click -> [5] Button 'Tara'"  # verified: nothing to warn the model about
    assert ctx.state["last_outcome"].verified
    assert "changed after click" in ctx.state["last_outcome"].evidence


def test_ui_act_set_text_that_cannot_be_read_back_is_unverified(monkeypatch):
    _desk(monkeypatch)
    ctx = _ctx()
    blind = SilentEdit(readable=False)
    ctx.state["ui_elems"], ctx.state["ui_items"] = {6: blind}, {6: {"role": "Edit", "name": "Ara"}}
    out = desktop.ui_act(ctx, 6, "set_text", "hello")
    assert blind.set_values == ["hello"]
    assert "(unverified) could not read back the value of [6] Edit 'Ara' after set_text" in out

    # a field that drops set_edit_text: the tool falls back to click + ctrl+a + typing, and nothing lands
    typed: list[str] = []
    keys: list[str] = []
    monkeypatch.setattr(computer, "press_keys", lambda combo: keys.append(combo))
    monkeypatch.setattr(computer, "type_text", lambda t: typed.append(t))
    dropped = SilentEdit(stores=False)
    ctx.state["ui_elems"] = {6: dropped}
    out = desktop.ui_act(ctx, 6, "set_text", "hello")
    select_all = "command+a" if desktop.IS_MAC and not desktop.IS_WIN else "ctrl+a"  # ⌘A on macOS, Ctrl+A elsewhere
    assert dropped.clicks == 1 and keys == [select_all] and typed == ["hello"]
    assert "(unverified) the field of [6] Edit 'Ara' is empty after set_text" in out

    landed = SilentEdit(stores=True)
    ctx.state["ui_elems"] = {6: landed}
    out = desktop.ui_act(ctx, 6, "set_text", "hello")
    assert out == "set_text -> [6] Edit 'Ara'" and ctx.state["last_outcome"].verified


def _desktop_observer(ctx):
    obs = DesktopObserver.__new__(DesktopObserver)
    obs.ctx = ctx
    obs.last_outcome = None
    obs._rect = (0, 0, 400, 300)
    obs._frame = lambda item, action: None
    return obs


def test_desktop_observer_passes_the_ui_act_verdict_to_the_agent(monkeypatch):
    _desk(monkeypatch)
    monkeypatch.setattr(computer, "_pyautogui", lambda: SimpleNamespace(click=lambda *a: None))
    ctx = _ctx()
    button = SilentButton()
    ctx.state["ui_elems"], ctx.state["ui_items"] = {5: button}, {5: {"role": "Button", "name": "Tara"}}
    obs = _desktop_observer(ctx)
    item = Item("i1", "ax", "Button", "Tara", (0.1, 0.1, 0.2, 0.2), ref=5)
    obs.act("click", item)
    assert button.invoked == 1
    assert obs.last_outcome is not None and obs.last_outcome.status == "unverified"
    assert "was observed after click" in obs.last_outcome.evidence

    # a verified click
    ctx.state["ui_elems"] = {5: SilentButton(flips=True)}
    obs.act("click", item)
    assert obs.last_outcome is not None and obs.last_outcome.verified


def test_desktop_observer_never_reads_a_stale_verdict_after_a_pixel_click(monkeypatch):
    _desk(monkeypatch)
    clicks: list[tuple] = []
    monkeypatch.setattr(computer, "_pyautogui", lambda: SimpleNamespace(click=lambda *a: clicks.append(a)))
    ctx = _ctx()
    ctx.state["last_outcome"] = verified("click", "from an earlier action")
    obs = _desktop_observer(ctx)
    obs.act("click", Item("i2", "ocr", "text", "Tara", (0.2, 0.2, 0.3, 0.3)))
    assert len(clicks) == 1 and clicks[0] == (100, 75)
    assert obs.last_outcome is None and "last_outcome" not in ctx.state
