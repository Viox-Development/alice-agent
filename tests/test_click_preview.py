"""The click preview costs no time of its own (#1597): the pointer goes to the target while the checks run, only what
is missing of the Drive speed's preview is waited, and a click that is not sent takes the pointer off the screen."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice.computer_agent import Screen, Shot
from alice.hud import client, views
from alice.modes import drive, step_confirm
from alice.tools import browser_ext, computer
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config
from tests.test_browser_ext_page import page
from tests.test_browser_ext_page import os_input  # noqa: F401 - the fixture

SLOW, WAIT = 0.12, {"deliberate": 0.8, "balanced": 0.4, "fast": 0.0}


@pytest.fixture
def desk(monkeypatch, tmp_path):
    """HUD on, a fake mouse. log: what happened in order; waited: the time asked of sleep."""
    log: list = []
    waited: list[float] = []

    class Pg:
        def click(self, x, y, **_kw):
            log.append(("click", x, y))

        def position(self):
            return 0, 0

    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda m: log.append((m["kind"], m.get("action") or m.get("id"))) or True)
    monkeypatch.setattr(computer, "_pyautogui", lambda: Pg())
    monkeypatch.setattr(views.time, "sleep", waited.append)
    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.state["screen"] = {"scale": 2.0, "left": 100, "top": 0}
    return ctx, log, waited


def speed(ctx, name):
    ctx.config.data.setdefault("drive", {})["speed"] = name


def slow_check(monkeypatch, log):
    real = time.monotonic
    late = [0.0]
    monkeypatch.setattr(views.time, "monotonic", lambda: real() + late[0])

    def signature(_monitor):
        if not any(e[0] == "check" for e in log):
            log.append(("check", ""))
            late[0] += SLOW  # the check took this long

    monkeypatch.setattr(computer, "_screen_signature", signature)


@pytest.mark.parametrize("name", ["deliberate", "balanced", "fast"])
def test_the_checks_run_while_the_pointer_is_on_its_way(desk, monkeypatch, name):
    ctx, log, waited = desk
    speed(ctx, name)
    slow_check(monkeypatch, log)
    computer.Computer().run(ctx, "click", x=10, y=20)
    kinds = [e for e in log if e[0] in ("cursor", "check", "click")]
    assert kinds == [("cursor", "move"), ("check", ""), ("cursor", "click"), ("click", 120, 40)]
    missing = sum(w for w in waited if w > 0.06)
    assert missing == (pytest.approx(WAIT[name] - SLOW, abs=0.05) if WAIT[name] else 0)


def test_checks_longer_than_the_preview_leave_nothing_to_wait_for(desk, monkeypatch):
    ctx, log, waited = desk
    slow_check(monkeypatch, log)
    monkeypatch.setattr("tests.test_click_preview.SLOW", 0.5)
    computer.Computer().run(ctx, "click", x=10, y=20)
    assert not [w for w in waited if w > 0.06] and log.count(("click", 120, 40)) == 1


def test_a_target_the_checks_refuse_is_taken_off_the_screen(desk):
    ctx, log, _waited = desk
    ctx.config.data["drive"]["allow_drive_mode"] = False
    with pytest.raises(drive.DriveNotAllowed):
        computer.Computer().run(ctx, "click", x=10, y=20)
    assert log[0] == ("cursor", "move") and log[-1] == ("clear", "computer")
    assert not [e for e in log if e[0] == "click"]


def test_the_pointer_stays_while_the_user_is_asked_and_leaves_after_skip(desk):
    ctx, log, waited = desk
    ctx.state[step_confirm.STATE_KEY] = True
    answers = ["now", "cancel"]
    asked_at: list = []

    def ask(what, seconds, target=None):
        asked_at.append(len(log))
        assert seconds < views.Aim.HOLD
        return answers.pop(0)

    ctx.state["agent"] = SimpleNamespace(ui=type("Ui", (), {"ask_confirm": staticmethod(ask)})())
    computer.Computer().run(ctx, "click", x=10, y=20)
    assert asked_at == [1] and log[0] == ("cursor", "move") and ("click", 120, 40) in log
    log.clear()
    assert "SKIPPED" in computer.Computer().run(ctx, "click", x=10, y=20).text
    assert log == [("cursor", "move"), ("clear", "computer")]


def test_the_kill_switch_during_the_preview_stops_the_click(desk, monkeypatch):
    from alice.safety.killswitch import global_kill_switch

    ctx, log, _waited = desk
    monkeypatch.setattr(views.time, "sleep", lambda s: global_kill_switch._abort.set())
    try:
        with pytest.raises(ToolError, match="kill switch"):
            computer.Computer().run(ctx, "click", x=10, y=20)
    finally:
        global_kill_switch._abort.clear()
    assert log == [("cursor", "move"), ("clear", "computer")]


@pytest.mark.parametrize("name", ["deliberate", "balanced", "fast"])
def test_the_slower_agent_follows_the_drive_speed(desk, name):
    ctx, log, waited = desk
    speed(ctx, name)
    Screen(ctx).act({"action": "click", "point": [500, 250]}, Shot("", 0, 0, 1000, 1000, [], ""))
    assert log[-1] == ("click", 250, 500)
    assert sum(waited) == pytest.approx(WAIT[name], abs=0.05)


@pytest.mark.parametrize("name", ["balanced", "fast"])
def test_the_extensions_click_follows_the_drive_speed(desk, os_input, monkeypatch, name):  # noqa: F811
    ctx, log, _waited = desk
    speed(ctx, name)
    monkeypatch.setattr(client, "active", True)
    waited: list[float] = []
    monkeypatch.setattr(views, "rest", lambda since, pause: waited.append(pause))
    p, _hub = page()
    p.s.owner = ctx
    p.mouse.click(100, 50)
    assert waited == [WAIT[name]] and os_input.pg.calls[-1][:2] == ("click", (100, 130))


# ------------------------------------------------------------- the extension's real clicks and keys are ALICE's input


def real_inputs(p):
    a, b = browser_ext.ExtLocator(p, 1), browser_ext.ExtLocator(p, 2)
    return {"click": lambda: p.mouse.click(10, 10), "move": lambda: p.mouse.move(10, 10), "down": p.mouse.down,
            "element": a.click, "drag": lambda: a.drag_to(b), "press": lambda: p.keyboard.press("Enter"),
            "type": lambda: p.keyboard.type("a"), "hold": lambda: p.keyboard.down("Shift")}


@pytest.mark.parametrize("what", ["click", "move", "down", "element", "drag", "press", "type", "hold"])
def test_the_extension_sends_nothing_while_the_user_has_the_mouse(os_input, tmp_path, what):  # noqa: F811
    p, _hub = page()
    p.s.owner = ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.config.data["drive"]["on_takeover"] = "stop"
    drive.monitor.taken_at, drive.monitor.why = 1.0, "a click"
    try:
        with pytest.raises(drive.UserTakeover):
            real_inputs(p)[what]()
    finally:
        drive.new_turn()
    assert os_input.pg.calls == [] and os_input.keys == []


def test_with_drive_off_the_extension_clicks_inside_the_page(os_input, tmp_path):  # noqa: F811
    p, hub = page()
    p.s.owner = ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.config.data["drive"]["allow_drive_mode"] = False
    browser_ext.ExtLocator(p, 3).click()
    assert os_input.pg.calls == [] and hub.runs("click")
