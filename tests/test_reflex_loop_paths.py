"""Reflex loop edge paths: failures of the observer, the decider and the action, visual clicks that repeat or fail,
the special actions, typed text and the fast-model text writer. Fakes only: no screen, no model."""

from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from alice.decider import Answer, Decision, DeciderError
from alice.reflex.loop import VISUAL_KEY, ReflexLoop, _named_in_goal, make_text_writer, rank
from alice.reflex.observers import Element, Observation


class Obs:
    kind = "fake"

    def __init__(self, elements=None, observe_error=None, image=None, click_error=None, act_error=None):
        self.elements = elements if elements is not None else [Element(1, "button", "Next", False),
                                                              Element(2, "input", "Name", True)]
        self.observe_error, self.image, self.click_error, self.act_error = observe_error, image, click_error, act_error
        self.actions: list = []
        self.typed: dict[int, str] = {}  # what was typed into each field (the observation shows it, like a real input)

    def observe(self):
        if self.observe_error:
            raise self.observe_error
        els = [Element(e.id, e.kind, e.label, e.editable, self.typed.get(e.id, e.value), e.in_view)
               for e in self.elements]
        return Observation("Setup", "desktop", els)

    def snapshot(self):
        if isinstance(self.image, Exception):
            raise self.image
        return self.image

    def click_at(self, fx, fy):
        self.actions.append(("click_at", round(fx, 2), round(fy, 2)))
        if self.click_error:
            raise self.click_error

    def click(self, i):
        self.actions.append(("click", i))
        if self.act_error:
            raise self.act_error

    def type(self, i, text, submit):
        self.actions.append(("type", i, text))
        self.typed[i] = text  # the field shows the typed text (so the type can be verified)

    def scroll(self, down):
        self.actions.append(("scroll", down))

    def back(self):
        self.actions.append(("back",))

    def press_enter(self):
        self.actions.append(("enter",))


def text_decision(pick, conf=0.9, done=0.0):
    return Decision({"next": Answer("choice", pick, conf), "done": Answer("noul", done, 1.0)}, "fake", 0.0)


def visual_decision(pick=VISUAL_KEY, seen=0.95, box=(0.4, 0.4, 0.6, 0.6)):
    l, t, r, b = box
    return Decision({"next": Answer("choice", pick, 0.8), "done": Answer("noul", 0.0, 0.9),
                     "target_visible": Answer("noul", seen, 0.9),
                     "target": Answer("box", {"left": l, "top": t, "right": r, "bottom": b}, 0.7)}, "fake", 0.0)


def far_only():
    """The close-up answer that leaves the view from afar in charge (it isn't sure)."""
    return Decision({"target_visible": Answer("noul", 0.2, 0.9),
                     "target": Answer("box", {"left": 0, "top": 0, "right": 0.1, "bottom": 0.1}, 0.5)}, "fake", 0.0)


class Script:
    """Answers each decide() with the next scripted item: a Decision, or an exception to raise."""

    names = ["fake"]

    def __init__(self, *answers, images=False):
        self.answers, self.supports_images, self.calls = list(answers), images, []

    def decide(self, state, questions, images=None):
        self.calls.append((state, questions))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def run(obs, dec, goal="finish the setup", **kw):
    lines: list[str] = []
    res = ReflexLoop(obs, dec, settle=0, emit=lines.append).run(goal, **kw)
    return res, lines


# ------------------------------------------------------------------ rank and _named_in_goal


def test_rank_skips_elements_with_nothing_to_show():
    els = [Element(1, "div", "", False), Element(2, "input", "", True), Element(3, "a", "Next", False)]
    assert [e.id for e in rank(els, "next", 10, set())] == [3, 2]


def test_only_a_click_can_be_named_in_the_goal():
    el = Element(1, "input", "Name", True)
    assert _named_in_goal("type_1", {"type_1": el}, [el], "type the name") is False


# ------------------------------------------------------------------ failures


def test_an_observation_error_ends_the_run():
    res, _ = run(Obs(observe_error=OSError("UIA gone")), Script())
    assert (res.status, res.steps, res.reason) == ("error", 0, "observation error: UIA gone")


def test_a_decision_engine_error_ends_the_run():
    res, _ = run(Obs(), Script(DeciderError("quota")))
    assert res.status == "error" and res.reason == "decision engine error: quota" and res.title == "Setup"


def test_a_failed_action_is_logged_in_english_and_the_loop_goes_on():
    obs = Obs(act_error=RuntimeError("element is gone"))
    res, _ = run(obs, Script(text_decision("click_1"), text_decision("done", done=0.9)))
    assert res.status == "done" and res.log == ["1. click_1 -> ERROR element is gone"]  # was the Turkish "HATA"


def test_the_step_limit_runs_out():
    res, _ = run(Obs(), Script(text_decision("scroll_down"), text_decision("scroll_up")), max_steps=2)
    assert (res.status, res.steps, res.reason) == ("max_steps", 2, "the step limit ran out")


def test_special_actions_go_to_the_observer():
    obs = Obs()
    run(obs, Script(text_decision("scroll_up"), text_decision("back"), text_decision("press_enter"),
                    text_decision("done", done=0.9)))
    assert obs.actions == [("scroll", False), ("back",), ("enter",)]


# ------------------------------------------------------------------ typing


def test_a_single_input_is_typed_into_any_field():
    obs = Obs()
    res, _ = run(obs, Script(text_decision("type_2"), text_decision("done", done=0.9)), inputs={"email": "a@b.test"})
    assert obs.actions == [("type", 2, "a@b.test")] and res.log == ["1. Type into input 'Name' <- 'a@b.test'"]


def test_typing_without_a_text_writer_is_an_error_not_a_guess():
    obs = Obs()
    res, _ = run(obs, Script(text_decision("type_2"), text_decision("done", done=0.9)))
    assert obs.actions == [] and res.log == ["1. type_2 -> ERROR no text generator"]


def test_text_writer_asks_the_fast_model_and_keeps_the_lines():
    calls = []

    def chat(tier, messages, **kw):
        calls.append((tier, messages, kw))
        return SimpleNamespace(text='```\n1\n2\n3\n```')

    write = make_text_writer(SimpleNamespace(chat=chat))
    text = write("write 1 to 3 one under another", "input 'Body'")
    assert text == "1\n2\n3"
    tier, messages, kw = calls[0]
    assert tier == "fast" and kw == {"temperature": 0, "max_tokens": 400}
    assert messages[1]["content"] == "Goal: write 1 to 3 one under another\nField: input 'Body'\nText to type:"


# ------------------------------------------------------------------ looking at the screen


def test_a_screenshot_error_falls_back_to_the_tree_and_says_why():
    obs = Obs(image=OSError("access denied"))
    res, lines = run(obs, Script(text_decision("done", done=0.9), images=True))
    assert res.status == "done"
    assert lines[0] == ("not looking at the screen; continuing with the accessibility tree only: "
                        "could not take a screenshot: access denied")


def test_a_failed_close_up_keeps_the_view_from_afar():
    obs = Obs(image=Image.new("RGB", (400, 300)))
    dec = Script(visual_decision(seen=0.75), DeciderError("timeout"), images=True)
    res, lines = run(obs, dec, goal="click Next")
    assert "could not look closer: timeout" in lines
    assert res.status == "clicked" and obs.actions == [("click_at", 0.5, 0.5)]


def test_a_visual_click_for_a_longer_goal_keeps_going_then_stops_on_the_same_place():
    obs = Obs(image=Image.new("RGB", (400, 300)))
    dec = Script(*[a for _ in range(3) for a in (visual_decision(), far_only())], images=True)
    res, _ = run(obs, dec, goal="click Next, then type the name")
    assert obs.actions == [("click_at", 0.5, 0.5)] * 2  # the third identical click is never made
    assert res.status == "needs_help" and res.reason == "clicking the same place again and again"


def test_a_failed_visual_click_is_logged_and_the_loop_goes_on():
    obs = Obs(image=Image.new("RGB", (400, 300)), click_error=RuntimeError("no window"))
    res, _ = run(obs, Script(visual_decision(), far_only(), text_decision("done", done=0.9), images=True),
                 goal="click Next")
    assert res.status == "done" and res.log == ["1. click on screen -> ERROR no window"]
