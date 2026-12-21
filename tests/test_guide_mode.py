"""Strict tool-layer Guide mode policy gate (issue #1366): zero actuation, enforced in code."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from alice.agent import Agent
from alice.modes import policy
from alice.modes.policy import GUIDE_ALLOWED_VERBS, ModePolicy, ModeRefusalError, current_mode, guard, set_mode
from alice.tools import computer, desktop
from alice.tools.base import ToolContext, ToolResult


def ctx_in(mode: str | None, tmp_path) -> ToolContext:
    ctx = ToolContext(cwd=tmp_path, config=SimpleNamespace(data={}))
    if mode:
        set_mode(ctx, mode)
    return ctx


# ------------------------------------------------------------------------------------------- policy
def test_modes_default_to_drive_and_unknown_values_are_rejected(tmp_path):
    ctx = ctx_in(None, tmp_path)
    assert current_mode(ctx) == "drive" and current_mode(None) == "drive"
    assert set_mode(ctx, "Dry-Run") == "dry_run" and current_mode(ctx) == "dry_run"
    ctx.state["execution_mode"] = "bogus"
    assert current_mode(ctx) == "drive"
    with pytest.raises(ValueError):
        set_mode(ctx, "warp")


def test_guide_allows_only_observation_and_guidance():
    g = ModePolicy("guide")
    for verb in ("point", "highlight", "circle", "arrow", "label", "clear", "say", "snapshot", "screenshot",
                 "ui_elements", "text"):
        assert g.allows_verb(verb), verb
    for verb in ("click", "double_click", "right_click", "type", "set_text", "press_keys", "key", "hold_keys",
                 "drag", "scroll", "goto", "run", "write"):
        assert not g.allows_verb(verb), verb
    assert ModePolicy("drive").allows_verb("click") and ModePolicy("dry_run").allows_verb("click")
    assert {"point", "highlight"} <= GUIDE_ALLOWED_VERBS


def test_guide_blocks_mutating_tool_risks_but_not_reads():
    g = ModePolicy("guide")
    for risk in ("write", "exec", "computer", "danger", "send"):
        assert not g.allows_tool("anything", risk)
    for risk in ("read", "network"):
        assert g.allows_tool("anything", risk)
    assert g.allows_tool("notes", "write")  # ALICE's own notes do not touch the computer


def test_refusal_is_structured_and_deterministic(tmp_path):
    ctx = ctx_in("guide", tmp_path)
    with pytest.raises(ModeRefusalError) as ex:
        guard(ctx, "computer", "click")
    e = ex.value
    assert e.kind == "guide_mode_refusal" and str(e).startswith("guide_mode_refusal: 'computer click' was blocked")
    assert (e.tool, e.verb, e.mode) == ("computer", "click", "guide")
    guard(ctx, "computer", "screenshot")
    guard(ctx_in("drive", tmp_path), "computer", "click")


# ------------------------------------------------------------------------------------------- the dispatcher
class Spy:
    def __init__(self):
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        def record(*a, **k):
            self.calls.append((name, a, k))

        return record


class Boom:
    name = "write_file"
    risk = "write"

    def risk_for(self, args):
        return self.risk

    def run(self, ctx, **kw):
        raise AssertionError("the tool must not run in Guide mode")


def fake_agent(ctx):
    a = SimpleNamespace(ctx=ctx)
    a._mode_refusal = lambda tool, args: Agent._mode_refusal(a, tool, args)
    a._take_desktop = lambda tool: (_ for _ in ()).throw(AssertionError("must not get this far"))
    return a


def test_dispatcher_refuses_before_the_tool_runs(tmp_path):
    a = fake_agent(ctx_in("guide", tmp_path))
    res = Agent._run_tool(a, Boom(), {"path": "x.txt", "content": "hi"})
    assert isinstance(res, ToolResult) and res.is_error and res.text.startswith("guide_mode_refusal")


def test_dispatcher_lets_read_only_calls_through(tmp_path):
    a = fake_agent(ctx_in("guide", tmp_path))
    read_tool = SimpleNamespace(name="read_file", risk="read", risk_for=lambda args: "read")
    assert Agent._mode_refusal(a, read_tool, {"path": "x"}) is None
    shot = SimpleNamespace(name="computer", risk="computer", risk_for=lambda args: "read" if args.get("action") ==
                           "screenshot" else "computer")
    assert Agent._mode_refusal(a, shot, {"action": "screenshot"}) is None
    assert Agent._mode_refusal(a, shot, {"action": "click"}).is_error
    drive = fake_agent(ctx_in("drive", tmp_path))
    assert Agent._mode_refusal(drive, Boom(), {}) is None


def test_scripted_planner_in_guide_mode_never_reaches_input_apis(tmp_path, monkeypatch):
    """point + click + type + press_keys: point passes, nothing reaches pyautogui / UIA / Playwright."""
    from alice.tools.browser import Browser
    from alice.tools.computer import Computer, ComputerTask
    from alice.tools.desktop import UIAct
    from alice.tools.meta import Reflex

    pg = Spy()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "type_text", lambda text: pg.calls.append(("type_text", text)))
    monkeypatch.setattr(computer, "press_keys", lambda keys: pg.calls.append(("press_keys", keys)))
    wrapper = Spy()
    ctx = ctx_in("guide", tmp_path)
    ctx.state["ui_elems"] = {1: wrapper}
    ctx.state["ui_items"] = {1: {"role": "Button", "name": "OK"}}
    import alice.tools.browser as browser_mod

    monkeypatch.setattr(browser_mod, "get_browser", lambda c: (_ for _ in ()).throw(AssertionError("Playwright")))

    plan = [(Computer(), {"action": "click", "x": 10, "y": 10}), (Computer(), {"action": "type", "text": "hi"}),
            (Computer(), {"action": "key", "keys": "ctrl+s"}), (UIAct(), {"element_id": 1, "action": "click"}),
            (UIAct(), {"element_id": 1, "action": "set_text", "text": "x"}),
            (Browser(), {"action": "click", "element_id": 3}), (Browser(), {"action": "goto", "url": "https://x.y"}),
            (ComputerTask(), {"goal": "open settings"}), (Reflex(), {"goal": "click OK", "target": "desktop"})]
    for tool, args in plan:
        with pytest.raises(ModeRefusalError):
            tool.run(ctx, **args)
    guard(ctx, "hud", "point")  # the guidance verb passes
    assert pg.calls == [] and wrapper.calls == []


def test_observer_refuses_input_and_does_not_steal_focus_in_guide(tmp_path, monkeypatch):
    from alice.reflex import observers
    from alice.reflex.observers import DesktopObserver
    from alice.reflex.perceive import Item

    focused: list[str] = []
    monkeypatch.setattr(desktop, "focus_window", lambda t: focused.append(t))
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda ctx, title, limit, hwnd: ("Notepad", []))
    unparked: list[tuple[int, int]] = []
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: unparked.append((x, y)))
    monkeypatch.setattr(observers, "ocr_available", lambda: (False, ""))
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    monkeypatch.setattr(observers, "foreground_title", lambda: "Notepad")
    pg = Spy()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    ctx = ctx_in("guide", tmp_path)
    obs = DesktopObserver(ctx=ctx, window_title="Notepad", goal="show me where to save")
    monkeypatch.setattr(obs, "snapshot", lambda hwnd=0: Image.new("RGB", (100, 100)))
    monkeypatch.setattr(obs, "_target_hwnd", lambda: 0)
    monkeypatch.setattr(obs, "_window", lambda: 0)
    obs._rect = (0, 0, 100, 100)
    obs.screen()
    assert focused == []  # reading the screen in Guide mode never brings a window to the front
    assert unparked == []  # nor moves a mouse parked in a corner (#1368)
    with pytest.raises(ModeRefusalError):
        obs.act("click", Item("i1", "ax", "Button", "Save", (0.1, 0.1, 0.2, 0.2), ref=1))
    assert pg.calls == []
    set_mode(ctx, "drive")
    obs.screen()
    assert focused == ["Notepad"]


def test_policy_module_exports():
    assert policy.MODES == ("drive", "guide", "dry_run", "background")


def test_screen_agent_stops_with_refused_on_a_guide_refusal_and_never_retries():
    """#1366 + #1364: a refusal from the observer's guard is final; the recovery ladder does not try again."""
    from alice.modes.policy import ModeRefusalError
    from alice.reflex.agent import ScreenAgent
    from tests.bench.scenarios import ScriptedDecider
    from tests.fixtures.fixture_app import FixtureApp, FixtureObserver

    class Guarded(FixtureObserver):
        tries = 0

        def act(self, action, item=None, text="", keys="", drop=None):
            Guarded.tries += 1
            raise ModeRefusalError("reflex", action)

    app = FixtureApp(query="old", result="Results for 'old'")
    res = ScreenAgent(Guarded(app), ScriptedDecider([{"action": "click", "item": "Button 'Clear'"}] * 3),
                      settle=0).run("Clear the search", max_steps=6)
    assert res.status == "refused" and Guarded.tries == 1 and app.events == []
