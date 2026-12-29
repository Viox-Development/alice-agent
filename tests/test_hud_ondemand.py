"""#1557: Guide and Preview draw on the HUD even when `[hud] enabled = false`: the HUD is reached, or started for the
drawings and closed again when idle, or the model is told plainly that nothing can be shown."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.hud import client, ondemand
from alice.hud.guide_overlay import GuideError, GuideOverlay, Target
from alice.hud.ondemand import IDLE_STOP, OFF, OnDemandHud, guide_tint


class FakeSv:
    def __init__(self, port):
        self.port = port
        self.stopped = False
        self.unsupported = False

    def alive(self):
        return not self.stopped

    def stop(self):
        self.stopped = True


class World:
    """A clock, and which ports listen."""

    def __init__(self):
        self.now = 100.0
        self.bound: set[int] = set()
        self.started: list[FakeSv] = []
        self.bind_on_start = True
        self.live = False

    def make(self, port):
        sv = FakeSv(port)
        self.started.append(sv)
        if self.bind_on_start:
            self.bound.add(port)
        return sv

    def sleep(self, s):
        self.now += s


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(client, "active", False)
    monkeypatch.setattr(client, "drawing", False)
    monkeypatch.setattr(client, "_port", client._port)
    return World()


def hud(world, unsupported=None):
    return OnDemandHud(listen=lambda p: p in world.bound, make=world.make, unsupported=lambda: unsupported,
                       clock=lambda: world.now, sleep=world.sleep, watch=False, wanted=lambda: world.live)


def cfg(**hud):
    return SimpleNamespace(data={"hud": {"port": 41999, **hud}})


def test_reaches_a_hud_that_already_listens(world):
    world.bound.add(41999)
    h = hud(world)
    assert h.ensure(cfg()) == ""
    assert world.started == [] and client.pointing() and not client.active and client._port == 41999


def test_starts_a_hud_when_none_listens_and_closes_it_when_idle(world):
    h = hud(world)
    assert h.ensure(cfg()) == ""
    assert [s.port for s in world.started] == [41999] and client.drawing and not client.active
    world.now += 60
    assert h.ensure(cfg()) == "" and len(world.started) == 1  # running: not started twice
    world.now += IDLE_STOP - 1
    assert h.stop_if_idle() is False
    world.now += 2
    assert h.stop_if_idle() is True
    assert world.started[0].stopped and client.pointing() is False
    world.bound.clear()
    assert h.ensure(cfg()) == "" and len(world.started) == 2  # the next drawing starts it again


def test_it_does_not_close_while_alice_live_is_open(world):
    h = hud(world)
    h.ensure(cfg())
    world.now += IDLE_STOP * 5
    world.live = True
    assert h.stop_if_idle() is False
    world.live = False
    assert h.stop_if_idle() is True


def test_off_in_settings_says_so_without_starting(world):
    h = hud(world)
    assert h.ensure(cfg(start_for_guide=False)) == OFF
    assert world.started == [] and client.active is False
    world.bound.add(41999)  # the core's HUD is on: drawings go there whatever the setting
    assert h.ensure(cfg(start_for_guide=False)) == ""


def test_desktop_without_a_hud_says_why(world):
    why = hud(world, unsupported="no display").ensure(cfg())
    assert "can't open here (no display)" in why and "in words" in why and world.started == []


def test_a_hud_that_never_listens_times_out_with_a_reason(world):
    world.bind_on_start = False
    why = hud(world).ensure(cfg())
    assert "didn't start in time" in why and len(world.started) == 1


def test_a_hud_that_opens_late_is_waited_for_and_not_started_again(world):
    world.bind_on_start = False
    h = hud(world)
    assert h.ensure(cfg()) == ondemand.SLOW
    assert h.ensure(cfg()) == ondemand.SLOW, "running, but nothing sent to it would arrive"
    world.bound.add(41999)
    assert h.ensure(cfg()) == "" and len(world.started) == 1


def test_a_hud_that_exits_unsupported_says_so(world):
    world.bind_on_start = False

    def make(port):
        sv = FakeSv(port)
        sv.unsupported = True
        world.started.append(sv)
        return sv

    h = OnDemandHud(listen=lambda p: False, make=make, unsupported=lambda: None, clock=lambda: world.now,
                    sleep=world.sleep, watch=False)
    assert "can't open on this desktop" in h.ensure(cfg())


def test_without_a_config_the_last_one_is_used(world, monkeypatch):
    h = hud(world)
    h.ensure(cfg(start_for_guide=False))
    assert h.ensure() == OFF  # Preview's steps draw with no config at hand


def test_guide_tint_from_settings():
    assert guide_tint(None) == "aqua"
    assert guide_tint(cfg(guide_tint="orange")) == "orange"
    assert guide_tint(cfg(guide_tint="nope")) == "aqua"
    assert set(ondemand.TINTS) <= {"aqua", "blue", "green", "yellow", "orange", "pink", "violet", "red", "gray"}


# ------------------------------------------------------------------ the overlay and the tool
def test_overlay_raises_the_reason_and_draws_in_the_chosen_tint():
    sent: list[dict] = []
    ctx = SimpleNamespace(config=cfg(guide_tint="violet"), state={})
    g = GuideOverlay(ctx, send=lambda kind, **f: sent.append({"kind": kind, **f}) or True,
                     bounds=lambda: (0, 0, 1000, 1000), ensure=lambda c: "")
    g.circle(Target(rect=(10, 10, 50, 50)))
    assert sent[-1]["tint"] == "violet"
    off = GuideOverlay(ctx, send=lambda kind, **f: True, bounds=lambda: (0, 0, 1000, 1000),
                       ensure=lambda c: "overlay off; tell the user the steps in words")
    with pytest.raises(GuideError, match="in words"):
        off.label("Click Save")


def test_overlay_with_the_real_client_asks_the_hud_first(monkeypatch):
    asked: list = []
    monkeypatch.setattr(ondemand, "ensure", lambda c=None: asked.append(c) or "no HUD here")
    ctx = SimpleNamespace(config=cfg(), state={})
    with pytest.raises(GuideError, match="no HUD here"):
        GuideOverlay(ctx).label("x")
    assert asked == [ctx.config]


def test_guide_tool_starts_the_overlay_and_draws(monkeypatch, tmp_path):
    from alice.tools.base import ToolContext
    from alice.tools.guidetool import Guide

    shown: list[dict] = []
    monkeypatch.setattr(ondemand, "ensure", lambda c=None: "")
    monkeypatch.setattr(client, "show", lambda kind, **f: shown.append({"kind": kind, **f}) or True)
    monkeypatch.setattr("alice.hud.guide_overlay.client.show", client.show)
    monkeypatch.setattr("alice.hud.guide_overlay.screen_bounds", lambda: (0, 0, 2000, 2000))
    out = Guide().run(ToolContext(cwd=tmp_path, config=cfg(guide_tint="green")), action="circle", x=100, y=100,
                      w=40, h=20, text="Save")
    assert not out.is_error, out.text
    assert shown and shown[-1]["kind"] == "circle" and shown[-1]["tint"] == "green"


def test_preview_starts_the_overlay_or_skips_quietly(monkeypatch):
    from alice.modes import dry_run

    step = SimpleNamespace(n=1, verb="click", box=None, point=(10, 20))
    monkeypatch.setattr(ondemand, "ensure", lambda c=None: "no HUD")
    assert dry_run.preview_on_hud(step) is False
    drawn: list = []
    monkeypatch.setattr(ondemand, "ensure", lambda c=None: "")
    monkeypatch.setattr("alice.hud.views.click_target", lambda x, y, action: drawn.append((x, y)) or True)
    assert dry_run.preview_on_hud(step) is True and drawn == [(10, 20)]


def test_listening_detects_a_bound_port():
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    try:
        assert ondemand.listening(s.getsockname()[1]) is True
    finally:
        s.close()


def test_the_hud_opens_without_the_command_line(tmp_path):
    """The first mark waits for this process: the agent, the providers and the tools stay out of it."""
    code = ("import runpy, sys\n"
            "from alice.hud import window\n"
            "window.run = lambda port, hud, alive: print('run', port, sorted(hud)[:1] != [], alive()) or 3\n"
            "sys.argv = ['alice', 'hud', '--port', '41999', '--parent', str(__import__('os').getpid())]\n"
            "try:\n    runpy.run_module('alice', run_name='__main__')\n"
            "except SystemExit as e:\n    print('exit', e.code)\n"
            "print([m for m in ('alice.cli', 'alice.agent', 'alice.tools.computer') if m in sys.modules])\n")
    root = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "ALICE_HOME": str(tmp_path), "PYTHONUTF8": "1"}, timeout=120)
    assert p.stdout.split("\n")[:3] == ["run 41999 True True", "exit 3", "[]"], p.stderr[-2000:]


def test_a_hud_started_while_the_idle_one_closes_is_closed_when_idle_too(world, monkeypatch):
    monkeypatch.setattr(ondemand, "WATCH_EVERY", 0.01)
    h = OnDemandHud(listen=lambda p: p in world.bound, make=world.make, unsupported=lambda: None,
                    clock=lambda: world.now, sleep=world.sleep, wanted=lambda: world.live)
    assert h.ensure(cfg()) == ""
    first = world.started[0]

    def stop():  # closing takes a moment: its port is free and something is drawn again meanwhile
        first.stopped = True
        world.bound.clear()
        assert h.ensure(cfg()) == ""

    first.stop = stop
    world.now += IDLE_STOP + 1
    until = time.monotonic() + 3
    while len(world.started) < 2 and time.monotonic() < until:
        time.sleep(0.01)
    assert len(world.started) == 2
    time.sleep(0.05)
    world.now += IDLE_STOP + 1
    while not world.started[1].stopped and time.monotonic() < until:
        time.sleep(0.01)
    assert world.started[1].stopped
