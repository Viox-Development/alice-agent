"""Tiered action routing and the S1 decision cache (issue #1359)."""

from __future__ import annotations

import time

from PIL import Image

from alice.decider import Answer, Decision, _validate
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen
from alice.reflex.router import ActionRouter, DecisionCache, decision_cache, prerank


def items(*specs):
    return [Item(f"i{n}", src, role, label, (0.1, 0.1 * n, 0.3, 0.1 * n + 0.05), editable=role == "Edit", ref=n)
            for n, (src, role, label) in enumerate(specs, 1)]


# ------------------------------------------------------------------------------------------- routing
def test_browser_form_uses_dom_settings_toggle_uses_uia_canvas_falls_back_to_vision():
    r = ActionRouter()
    form = items(("dom", "textbox", "Email"), ("dom", "button", "Subscribe"))
    assert r.route("type my email into Email and press Subscribe", target="browser", items=form).tier == "s1"
    toggle = items(("ax", "CheckBox", "Bluetooth"), ("ax", "Button", "Back"))
    dec = r.route("turn Bluetooth off", target="desktop", items=toggle)
    assert dec.tier == "s1" and "UIA" in dec.reason and not dec.vision
    canvas = items(("ocr", "text", "Score 120"))  # a canvas game: only OCR text, nothing structured
    assert r.route("press the red start button", items=canvas).vision
    unnamed = items(("ax", "Button", "Back"))  # structured, but nothing the goal names
    assert r.route("click the gear icon", items=unnamed).vision


def test_native_route_and_game_sessions():
    r = ActionRouter()
    assert r.route("next tab", native=True).tier == "api"
    assert r.route("move the card", items=items(("ax", "Button", "card")), game=True).vision


def test_escalation_after_low_confidence_missing_or_one_failure():
    r = ActionRouter()
    ok = items(("ax", "Button", "Save"))
    assert not r.route("click Save", items=ok).vision
    assert r.route("click Save", items=ok, last_confidence=0.2).vision
    assert r.route("click Save", items=ok, missing=0.9).vision
    assert r.route("click Save", items=ok, s1_failures=1).vision
    assert not r.route("click Save", items=ok, vision_available=False, s1_failures=3).vision


def test_routing_is_cheap():
    r = ActionRouter()
    many = items(*[("ax", "Button", f"Button number {n}") for n in range(60)])
    t0 = time.perf_counter()
    single = []
    for _ in range(100):
        single.append(r.route("click Button number 42", items=many).ms)
    # The average, and the fastest single call: one call can be preempted by other test workers (#1432).
    assert (time.perf_counter() - t0) / 100 * 1000 < 5 and min(single) < 5


def test_prerank_orders_by_goal_words():
    ranked = prerank(items(("ax", "Button", "Cancel"), ("ax", "Button", "Save file"), ("ocr", "text", "Save")),
                     "save the file")
    assert [it.label for _s, it in ranked] == ["Save file", "Cancel"]  # OCR text is not a structured candidate


# ------------------------------------------------------------------------------------------- cache
def test_cache_hits_expire_and_invalidate():
    c = DecisionCache(ttl=10)
    k = DecisionCache.key("sig", {"goal": "x"}, {}, "drive", "jev")
    assert c.get(k, now=0) is None and c.misses == 1
    c.put(k, "decision", now=0)
    assert c.get(k, now=5) == "decision" and c.hits == 1
    assert c.get(k, now=11) is None  # expired
    c.put(k, "decision", now=20)
    c.invalidate(k)
    assert c.get(k, now=21) is None
    assert DecisionCache.key("sig", {"goal": "x"}, {}, "guide") != DecisionCache.key("sig", {"goal": "x"}, {}, "drive")
    assert DecisionCache.key("sig2", {"goal": "x"}, {}) != DecisionCache.key("sig", {"goal": "x"}, {})
    small = DecisionCache(max_entries=2)
    for n in range(3):
        small.put(str(n), n, now=n)
    assert len(small) == 2 and small.get("0", now=3) is None


# ------------------------------------------------------------------------------------------- in the agent
class Screenful:
    """A window with a screenshot and structured items; clicking Save changes the title."""

    kind = "desktop"

    def __init__(self, labels=("Save", "Cancel"), source="ax"):
        self.labels = labels
        self.source = source
        self.saved = False
        self.acts = []

    def screen(self, goal=""):
        its = [Item(f"i{n}", self.source, "Button", lab, (0.1, 0.1 * n, 0.3, 0.1 * n + 0.05), ref=n)
               for n, lab in enumerate(self.labels, 1)]
        return Screen("Saved" if self.saved else "Editor", "desktop", its, image=Image.new("RGB", (200, 100)))

    def act(self, action, item=None, text="", keys="", drop=None):
        self.acts.append((action, item.label if item else None))
        if action == "click" and item is not None and item.label == "Save":
            self.saved = True

    def click_at(self, fx, fy):
        self.acts.append(("click_at", fx, fy))


class Engine:
    supports_images = True
    names = ["jev"]

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def decide(self, state, questions, images=None):
        _validate(questions)
        self.calls.append(images)
        s = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        crit = questions["item"].criteria if "item" in questions else {}
        key = next((k for k, v in crit.items() if f"'{s.get('item', '')}'" in v), next(iter(crit), "i1"))
        ans = {"action": Answer("choice", s.get("action", "click"), 0.95), "done": Answer("noul", s.get("done", 0.02), 0.9),
               "missing": Answer("noul", s.get("missing", 0.02), 0.9), "key": Answer("choice", "enter", 0.9)}
        if crit:
            ans["item"] = Answer("choice", key, 0.95)
            ans["drop"] = Answer("choice", key, 0.9)
        if "target" in questions:
            ans["target_visible"] = Answer("noul", 0.95, 0.9)
            ans["target"] = Answer("box", {"left": 0.4, "top": 0.4, "right": 0.5, "bottom": 0.5}, 0.9)
        return Decision(ans, "jev", 0.0)


def test_uia_solvable_task_sends_no_screenshot():
    obs = Screenful()
    eng = Engine([{"action": "click", "item": "Save"}, {"done": 0.95}])
    agent = ScreenAgent(obs, eng, settle=0)
    res = agent.run("click Save, then check that it saved")
    assert res.status == "done" and obs.saved
    assert eng.calls == [None, None] and agent.tiers == ["s1", "s1"]  # zero vision calls


def test_target_missing_from_the_list_escalates_to_vision_once():
    obs = Screenful(labels=("Save", "Cancel"))
    eng = Engine([{"action": "click", "item": "Save", "missing": 0.95}, {"action": "click_unlisted", "missing": 0.95},
                  {"done": 0.95}])
    agent = ScreenAgent(obs, eng, settle=0)
    agent.run("click the save icon in the toolbar, then check it")
    assert eng.calls[0] is None and eng.calls[1] is not None  # S1 first, then S2 with the screenshot
    assert agent.tiers[:2] == ["s1", "s2"]


def test_failed_s1_action_escalates_and_drops_the_cached_decision():
    obs = Screenful(labels=("Save", "Cancel"))
    eng = Engine([{"action": "click", "item": "Cancel"}, {"done": 0.95}])  # clicking Cancel changes nothing
    agent = ScreenAgent(obs, eng, settle=0)
    agent.run("click Cancel then Save")
    assert agent.tiers[0] == "s1" and agent.tiers[1] == "s2"
    assert len(agent.cache) == 0  # the failed S1 decision was dropped; the S2 one (with a screenshot) is not cached


def test_cached_decision_is_reused_without_an_engine_call():
    obs = Screenful()
    eng = Engine([{"action": "click", "item": "Save"}, {"done": 0.95}])
    first = ScreenAgent(obs, eng, settle=0)
    first.cache = decision_cache
    first.run("click Save, then check that it saved")
    calls = len(eng.calls)
    obs.saved = False  # the same screen again, same goal, a new agent (the tool called again)
    again = ScreenAgent(obs, eng, settle=0)
    again.cache = decision_cache
    res = again.run("click Save, then check that it saved")
    assert res.status == "done" and obs.saved and len(eng.calls) == calls  # both decisions came from the cache
    assert decision_cache.hits >= 2
