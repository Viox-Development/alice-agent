"""Dry-run / Preview mode (#1374): plan the real steps, preview them on the HUD, send no input."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.modes import dry_run as preview
from alice.modes.dry_run import PreviewPlan, RecordingObserver, intercept, preview_reflex
from alice.modes.policy import set_mode
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen
from alice.tools.base import ToolContext, ToolResult
from tests.test_screen_agent import Brain


class FixtureApp:
    """A sign-up form: a name field, a checkbox and Save. Any real input fails the test."""

    def __init__(self):
        self.name, self.checked, self.saved = "", False, False
        self._rect = (100, 200, 400, 300)  # left, top, width, height of the window on screen

    def screen(self, goal=""):
        return Screen("Sign-up", "desktop", [
            Item("i1", "ax", "Edit", "Name", (0.1, 0.1, 0.6, 0.2), self.name, editable=True, ref=1),
            Item("i2", "ax", "CheckBox", "Remember me", (0.1, 0.3, 0.4, 0.4), ref=2),
            Item("i3", "ax", "Button", "Save", (0.7, 0.8, 0.9, 0.9), ref=3)])

    def act(self, action, item=None, text="", keys="", drop=None):  # pragma: no cover - must never run
        raise AssertionError(f"real input in a dry run: {action} {getattr(item, 'label', '')}")

    def click_at(self, fx, fy):  # pragma: no cover
        raise AssertionError("real click in a dry run")

    def _point(self, item):
        left, top, w, h = self._rect
        return round(left + item.center[0] * w), round(top + item.center[1] * h)


@pytest.fixture()
def hud(monkeypatch):
    from alice.hud import client

    sent = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: sent.append(msg) or True)
    monkeypatch.setattr("alice.hud.views.time.sleep", lambda s: pytest.fail("the preview must not wait"))
    return sent


def test_three_step_task_is_planned_with_hud_previews_and_the_app_untouched(hud):
    app = FixtureApp()
    brain = Brain([{"action": "type_text", "field": "Name"}, {"action": "click", "item": "Remember me"},
                   {"action": "click", "item": "Save"}])
    agent = ScreenAgent(app, brain, settle=0)
    plan = PreviewPlan("fill the form")
    preview_reflex(agent, RecordingObserver(app, plan), plan, "fill the form",
                   ["type Ada into Name", "tick Remember me", "click Save"], inputs={"name": "Ada"})
    assert (app.name, app.checked, app.saved) == ("", False, False)
    assert [(s.verb, s.target) for s in plan.steps] == [("type_text", "Name"), ("click", "Remember me"),
                                                        ("click", "Save")]
    assert plan.steps[0].text == "Ada" and plan.steps[0].point == (240, 245)
    assert plan.steps[2].point == (420, 455)
    cursors = [m for m in hud if m.get("kind") == "cursor"]
    assert [(m["x"], m["y"], m["action"]) for m in cursors] == [(240, 245, "type"), (200, 305, "click"),
                                                                (420, 455, "click")]
    d = plan.to_dict()
    assert d["goal"] == "fill the form" and [s["n"] for s in d["steps"]] == [1, 2, 3]


def test_part_that_cannot_be_planned_from_this_screen_is_listed_not_dropped():
    app = FixtureApp()
    # "click Save" is planned by the rules of target.py, without the decision engine
    brain = Brain([{"action": "click", "missing": 0.95, "conf": 0.1}])
    plan = PreviewPlan("save then open the report")
    preview_reflex(ScreenAgent(app, brain, settle=0), RecordingObserver(app, plan, hud=False), plan, "goal",
                   ["click Save", "open the Archive tab"])
    assert [s.verb for s in plan.steps] == ["click", "next"]
    assert plan.steps[1].target == "open the Archive tab" and "not planned from this screen" in plan.steps[1].note


def test_card_lists_the_steps_with_run_live_and_cancel():
    plan = PreviewPlan("g")
    plan.add("reflex", "click", target="Save", point=(5, 6))
    plan.add("reflex", "press_key", keys="ctrl+s", confirm="ctrl+s may close something")
    card = plan.card()
    assert card["kind"] == "next_step" and card["options"] == ["Run live", "Cancel"]
    assert "1. click 'Save' at (5, 6)" in card["recap"] and "2. press key ctrl+s [would ask you first" in card["recap"]
    assert PreviewPlan().card()["recap"].endswith("No acting step was planned.")
    assert PreviewPlan().describe().startswith("dry run")


# ---------------------------------------------------------------------- the tool boundary
def ctx_in(mode, tmp_path) -> ToolContext:
    ctx = ToolContext(cwd=tmp_path, config=SimpleNamespace(data={}, agent={}))
    if mode:
        set_mode(ctx, mode)
    return ctx


def test_intercept_only_in_dry_run_and_only_for_acting_verbs(tmp_path):
    drive, dry = ctx_in("drive", tmp_path), ctx_in("dry_run", tmp_path)
    assert intercept(drive, "computer", "click") is None
    assert intercept(dry, "computer", "screenshot") is None and intercept(dry, "browser", "snapshot") is None
    out = intercept(dry, "computer", "click", point=(1, 2))
    assert out.startswith("DRY RUN") and "click at (1, 2)" in out
    assert [s.verb for s in preview.plan_of(dry).steps] == ["click"]


@pytest.fixture()
def no_input(monkeypatch):
    """Every OS / UIA / Playwright input path raises: a dry run must not reach any of them."""
    from alice.tools import computer, desktop

    def boom(*a, **k):
        raise AssertionError("real input in a dry run")

    for name in ("press_keys", "type_text", "hold_keys", "press_keys_game", "_pyautogui"):
        monkeypatch.setattr(computer, name, boom)
    monkeypatch.setattr(desktop, "collect_ui_elements", boom, raising=False)
    monkeypatch.setattr("alice.hud.client.active", False)


def test_computer_tool_records_clicks_keys_and_typing_without_input(tmp_path, no_input):
    from alice.tools.computer import Computer

    ctx = ctx_in("dry_run", tmp_path)
    ctx.state["screen"] = {"scale": 2.0, "left": 10, "top": 20}
    t = Computer()
    for kw in ({"action": "click", "x": 100, "y": 50}, {"action": "type", "text": "hello"},
               {"action": "key", "keys": "ctrl+s"}, {"action": "drag", "x": 1, "y": 1, "to_x": 5, "to_y": 5}):
        res = t.run(ctx, **kw)
        assert not res.is_error and res.text.startswith("DRY RUN"), kw
    steps = preview.plan_of(ctx).steps
    assert [(s.verb, s.point, s.text, s.keys) for s in steps] == [
        ("click", (210, 120), "", ""), ("type", None, "hello", ""), ("key", None, "", "ctrl+s"),
        ("drag", (12, 22), "", "")]


def test_ui_act_and_computer_task_record_and_return(tmp_path, no_input):
    from alice.tools.computer import ComputerTask
    from alice.tools.desktop import ui_act

    ctx = ctx_in("dry_run", tmp_path)
    assert ui_act(ctx, 7, "set_text", "x").startswith("DRY RUN")
    res = ComputerTask().run(ctx, goal="close every window")
    assert res.text.startswith("DRY RUN") and "close every window" in res.text
    assert [(s.tool, s.verb) for s in preview.plan_of(ctx).steps] == [("ui_act", "set_text"),
                                                                     ("computer_task", "run")]


def test_browser_tool_records_without_touching_playwright(tmp_path, monkeypatch):
    from alice.tools import browser

    monkeypatch.setattr(browser, "get_browser", lambda *a, **k: pytest.fail("no browser in a dry run"),
                        raising=False)
    ctx = ctx_in("dry_run", tmp_path)
    res = browser.Browser().run(ctx, action="click", element_id=4)
    assert res.text.startswith("DRY RUN") and "element_id 4" in res.text
    res = browser.Browser().run(ctx, action="goto", url="https://example.com")
    assert "url https://example.com" in res.text


def test_observers_never_send_input_in_a_dry_run(tmp_path, no_input):
    from alice.reflex.observers import DesktopObserver

    obs = DesktopObserver.__new__(DesktopObserver)
    obs.ctx = ctx_in("dry_run", tmp_path)
    obs.act("click", Item("i1", "ax", "Button", "Delete", (0, 0, 1, 1)))
    obs.act("press_key", keys="alt+f4")
    assert [(s.verb, s.target, s.keys) for s in preview.plan_of(obs.ctx).steps] == [
        ("click", "Delete", ""), ("press_key", "", "alt+f4")]


def test_agent_records_other_acting_tools_and_runs_reads(tmp_path):
    from alice.agent import Agent
    from alice.tools.base import EXEC, READ, Tool

    ran = []

    class Cmd(Tool):
        name, risk = "run_command", EXEC

        def run(self, ctx, command=""):
            ran.append(command)
            return ToolResult("ran")

        def summary(self, args):
            return args.get("command", "")

    class Look(Tool):
        name, risk = "read_file", READ

        def run(self, ctx, path=""):
            return ToolResult("ok")

    agent = Agent.__new__(Agent)
    agent.ctx = ctx_in("dry_run", tmp_path)
    res = agent._mode_refusal(Cmd(), {"command": "rm -rf build"})
    assert res is not None and res.text.startswith("DRY RUN") and ran == []
    assert agent._mode_refusal(Look(), {"path": "x"}) is None
    assert agent._mode_refusal(type("R", (Tool,), {"name": "reflex", "risk": "computer"})(), {}) is None
    assert preview.plan_of(agent.ctx).steps[0].target == "rm -rf build"
    agent.ctx = ctx_in("drive", tmp_path)
    assert agent._mode_refusal(Cmd(), {"command": "rm -rf build"}) is None


def test_reflex_tool_dry_run_returns_the_plan_card(tmp_path, monkeypatch, hud):
    from alice.tools import meta

    app = FixtureApp()
    monkeypatch.setattr("alice.reflex.observers.DesktopObserver", lambda ctx, title, goal, echoes=(): app)
    brain = Brain([{"action": "click", "item": "Save"}])
    ctx = ToolContext(cwd=tmp_path, config=SimpleNamespace(data={"reflex": {"plan": False}}, agent={}),
                      router=object(), decider=brain)
    monkeypatch.setattr("alice.reflex.agent.make_text_writer", lambda router: None, raising=False)
    monkeypatch.setattr("alice.reflex.loop.make_text_writer", lambda router: None)
    monkeypatch.setattr("alice.reflex.agent.make_translator", lambda router: None)
    monkeypatch.setattr("alice.reflex.agent.make_consultant", lambda router: None)
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    res = meta.Reflex().run(ctx, goal="click Save", target="desktop", title="Sign-up", dry_run=True)
    assert "DRY RUN" in res.text and "1. click 'Save'" in res.text and not res.is_error
    assert res.card["options"] == ["Run live", "Cancel"]
    assert "execution_mode" not in ctx.state  # the preview did not leave the context in dry run
    assert not app.saved


def test_instant_commands_preview_with_a_card(tmp_path):
    from alice.tools import meta

    ctx = ToolContext(cwd=tmp_path, config=SimpleNamespace(data={}, agent={}))
    res = meta.Reflex().run(ctx, goal="scroll down", target="desktop", dry_run=True)
    assert "dry run" in res.text and res.card["kind"] == "next_step"
    assert preview.plan_of(ctx).steps[0].verb == "scroll"


def test_scripts_default_to_dry_run_with_the_environment_switch():
    assert preview.scripts_default_to_dry_run({"ALICE_DRY_RUN": "1"})
    assert preview.scripts_default_to_dry_run({"ALICE_DRY_RUN": "yes"})
    assert not preview.scripts_default_to_dry_run({"ALICE_DRY_RUN": "0"})
    assert not preview.scripts_default_to_dry_run({})


@pytest.mark.parametrize("argv,env,expect_preview", [
    (["click Save", "--dry-run"], {}, True),
    (["click Save"], {"ALICE_DRY_RUN": "1"}, True),
    (["click Save", "--live"], {"ALICE_DRY_RUN": "1"}, False),
    (["click Save"], {}, False)])
def test_cli_reflex_dry_run_and_live(monkeypatch, tmp_path, argv, env, expect_preview):
    from alice import cli

    monkeypatch.delenv("ALICE_DRY_RUN", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    a = cli._reflex_parser().parse_args([*argv, "--target", "desktop"])
    seen = {}
    monkeypatch.setattr(cli, "Router", lambda cfg: object())
    monkeypatch.setattr(cli.Decider, "from_config", staticmethod(lambda *a, **k: object()))
    monkeypatch.setattr(cli, "cleanup", lambda ctx: None)
    monkeypatch.setattr("alice.tools.meta._preview_reflex",
                        lambda ctx, goal, *rest: seen.setdefault("preview", goal) and ToolResult("1. click 'Save'"))

    class Loop:
        def run(self, goal, **kw):
            seen["live"] = goal
            return SimpleNamespace(status="done", report=lambda: "done")

    monkeypatch.setattr("alice.reflex.agent.for_context", lambda *a, **k: Loop())
    monkeypatch.setattr("alice.reflex.observers.DesktopObserver", lambda *a, **k: object())
    rc = cli.reflex_cmd(SimpleNamespace(), a)
    assert rc == 0 and ("preview" in seen) is expect_preview and ("live" in seen) is (not expect_preview)
