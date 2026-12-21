"""[agent] screen_context = "change" (#1556): after a mouse or keyboard action the model gets a frame of the settled
screen with the action's result, only when the screen changed. "step" (the default) keeps today's behaviour: a
screenshot only when the model asks for one."""

from __future__ import annotations

import itertools
import sys

import pytest
from PIL import Image

from alice.config import default_config_dict
from alice.tools import computer
from alice.tools.base import ToolContext
from tests.conftest import make_config
from tests.test_computer_tool import make_fake_mss, pg, screen_delta, sleeps  # noqa: F401 - fixtures


@pytest.fixture
def settled(monkeypatch):
    """No real capture: record the settle waits instead."""
    calls: list[int] = []

    def fake(monitor=1, max_wait=computer.SETTLE_MAX):
        calls.append(monitor)
        return 0.2, True

    monkeypatch.setattr(computer, "settle_screen", fake)
    return calls


def _ctx(workdir, mode=None):
    extra = {} if mode is None else {"screen_context": mode}
    c = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}, screenshot_max_width=100, **extra))
    c.state["screen"] = {"scale": 1.0, "left": 0, "top": 0}
    return c


def test_default_is_step():
    assert default_config_dict()["agent"]["screen_context"] == "step"


@pytest.mark.parametrize("value,expected", [("change", "change"), ("CHANGE ", "change"), ("step", "step"),
                                            ("live", "step"), ("", "step"), (None, "step"), (3, "step")])
def test_mode_is_read_safely(workdir, value, expected):
    assert computer.screen_context(_ctx(workdir, value)) == expected


def test_step_mode_sends_no_frame(workdir, pg, settled, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss())
    r = computer.Computer().run(_ctx(workdir), action="click", x=1, y=1)
    assert r.images == [] and settled == []


def test_change_mode_adds_the_settled_frame_when_the_screen_changed(workdir, pg, settled, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss())
    r = computer.Computer().run(_ctx(workdir, "change"), action="click", x=1, y=1)
    assert r.text.startswith("click (1,1)\nscreenshot") and "after the screen settled" in r.text
    assert len(r.images) == 1 and settled == [1]  # the model does not need a turn to ask for it


@pytest.mark.parametrize("action,kw", [("type", {"text": "merhaba"}), ("key", {"keys": "ctrl+s"})])
def test_change_mode_covers_typing_and_keys(workdir, pg, settled, monkeypatch, action, kw):  # noqa: F811
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss())
    r = computer.Computer().run(_ctx(workdir, "change"), action=action, **kw)
    assert len(r.images) == 1


def test_change_mode_sends_no_frame_when_nothing_changed(workdir, pg, settled, monkeypatch):  # noqa: F811
    same = Image.new("L", (8, 8), 0)
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor=1: same)
    grabbed: list[int] = []
    monkeypatch.setattr(computer, "grab_screen", lambda *a, **k: grabbed.append(1) or ("x", "shot"))
    r = computer.Computer().run(_ctx(workdir, "change"), action="click", x=1, y=1)
    assert r.images == [] and grabbed == []
    assert "screen unchanged; no new screenshot" in r.text
    assert "did not change" in r.text  # the verification note still tells the model the click missed


def test_change_mode_sends_a_frame_when_the_change_cannot_be_checked(workdir, pg, settled, monkeypatch):  # noqa: F811
    """No capture to compare: better one frame too many than a model acting blind."""
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss())
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor=1: None)
    r = computer.Computer().run(_ctx(workdir, "change"), action="click", x=1, y=1)
    assert len(r.images) == 1


def test_change_mode_waits_for_the_screen_before_judging_the_action(workdir, pg, monkeypatch):  # noqa: F811
    order: list[str] = []
    seq = itertools.count()

    def sig(monitor=1):
        order.append("signature")
        return Image.new("L", (8, 8), 255 if next(seq) % 2 else 0)

    monkeypatch.setattr(computer, "_screen_signature", sig)
    monkeypatch.setattr(computer, "settle_screen", lambda monitor=1, max_wait=0: order.append("settle") or (0.1, True))
    monkeypatch.setattr(computer, "grab_screen", lambda *a, **k: ("x", "shot"))
    computer.Computer().run(_ctx(workdir, "change"), action="click", x=1, y=1)
    assert order == ["signature", "settle", "signature"]  # before, then settle, then the after-capture


@pytest.mark.parametrize("action,kw", [("wait", {"seconds": 0}), ("cursor_position", {})])
def test_change_mode_leaves_read_only_actions_alone(workdir, pg, settled, sleeps, action, kw):  # noqa: F811
    r = computer.Computer().run(_ctx(workdir, "change"), action=action, **kw)
    assert r.images == [] and settled == []


def test_explicit_screenshot_after_still_wins(workdir, pg, settled, sleeps, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss())
    r = computer.Computer().run(_ctx(workdir, "change"), action="click", x=1, y=1, screenshot_after=True)
    assert len(r.images) == 1 and settled == [] and sleeps == [0.4]


# ------------------------------------------------------------------ settle_screen
def test_settle_screen_without_a_capture_is_quiet(monkeypatch):
    def boom():
        raise RuntimeError("no display")

    monkeypatch.setattr("alice.tools.imaging.screen_capture", boom)
    assert computer.settle_screen(1) == (0.0, None)


def test_settle_screen_bad_monitor(monkeypatch):
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss())
    assert computer.settle_screen(9) == (0.0, None)


def test_settle_screen_still_screen_ends_after_the_reaction_window(monkeypatch):
    monkeypatch.setitem(sys.modules, "mss", make_fake_mss(width=64, height=36))
    waited, changed = computer.settle_screen(1, max_wait=1.0)
    assert changed is False and waited < 0.9  # nothing moved: not the full wait
