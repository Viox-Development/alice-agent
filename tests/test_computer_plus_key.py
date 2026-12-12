"""The plus key in key combinations: 'ctrl++' (zoom in) is ctrl and plus, '+' alone is plus. Splitting on every
'+' dropped the key, so 'ctrl++' pressed only ctrl and '+' pressed nothing while the tool reported 'key: +'."""

from __future__ import annotations

import ctypes
import sys
import types
from types import SimpleNamespace

import pytest

from alice.tools import computer
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


class Keys:
    def __init__(self):
        self.calls: list = []

    def press(self, key):
        self.calls.append(("press", key))

    def hotkey(self, *keys):
        self.calls.append(("hotkey", *keys))

    def keyDown(self, key):  # noqa: N802 - pyautogui name
        self.calls.append(("down", key))

    def keyUp(self, key):  # noqa: N802
        self.calls.append(("up", key))


@pytest.fixture
def pg(monkeypatch):
    keys = Keys()
    monkeypatch.setattr(computer, "_pyautogui", lambda: keys)
    monkeypatch.setattr(computer.time, "sleep", lambda s: None)
    return keys


@pytest.mark.parametrize(
    ("combo", "call"),
    [
        ("ctrl++", ("hotkey", "ctrl", "+")),
        ("ctrl + +", ("hotkey", "ctrl", "+")),
        ("ctrl+shift++", ("hotkey", "ctrl", "shift", "+")),
        ("+", ("press", "+")),
        ("++", ("press", "+")),
        ("ctrl+++shift", ("hotkey", "ctrl", "+", "shift")),
    ],
)
def test_press_keys_keeps_the_plus_key(combo, call, pg):
    computer.press_keys(combo)
    assert pg.calls == [call]


@pytest.mark.parametrize(
    ("combo", "call"),
    [
        ("ctrl+t", ("hotkey", "ctrl", "t")),
        ("Ctrl + Shift + T", ("hotkey", "ctrl", "shift", "t")),
        ("control+return", ("hotkey", "ctrl", "enter")),
        ("esc", ("press", "escape")),
        ("page up", ("press", "pageup")),
        ("ctrl+", ("press", "ctrl")),
        ("ctrl+-", ("hotkey", "ctrl", "-")),
        ("alt++tab", ("hotkey", "alt", "tab")),  # a doubled separator between two names is a typo
    ],
)
def test_other_combinations_are_split_as_before(combo, call, pg):
    computer.press_keys(combo)
    assert pg.calls == [call]


@pytest.mark.parametrize("combo", ["", "   "])
def test_press_keys_with_no_key_is_an_error_not_a_silent_success(combo, pg):
    with pytest.raises(ToolError, match="no key given"):
        computer.press_keys(combo)
    assert pg.calls == []


def test_hold_keys_holds_the_plus_key_too(pg):
    computer.hold_keys("shift++", 1)
    assert pg.calls == [("down", "shift"), ("down", "+"), ("up", "+"), ("up", "shift")]


def test_hold_keys_with_no_key_is_an_error(pg, monkeypatch):
    waited = []
    monkeypatch.setattr(computer.time, "sleep", waited.append)
    with pytest.raises(ToolError, match="no key given"):
        computer.hold_keys(" ", 2)
    assert pg.calls == [] and waited == []


def test_game_keys_send_the_plus_key_as_a_scan_code(monkeypatch):
    sent = []
    user32 = SimpleNamespace(
        MapVirtualKeyW=lambda vk, kind: vk,
        SendInput=lambda count, ref, size: sent.append((ref._obj.u.ki.wScan, ref._obj.u.ki.dwFlags)),
    )
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    win = types.ModuleType("pyautogui._pyautogui_win")
    win.keyboardMapping = {"ctrl": 0x11, "+": 0xBB}
    pkg = types.ModuleType("pyautogui")
    pkg._pyautogui_win = win
    monkeypatch.setitem(sys.modules, "pyautogui", pkg)
    monkeypatch.setitem(sys.modules, "pyautogui._pyautogui_win", win)
    monkeypatch.setattr(computer, "SCANCODES", True)
    monkeypatch.setattr(computer.time, "sleep", lambda s: None)
    computer.press_keys_game("ctrl++")
    assert sent == [(0x11, 0x08), (0xBB, 0x08), (0xBB, 0x0A), (0x11, 0x0A)]


def test_the_key_action_presses_plus(pg, workdir):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    result = computer.Computer().run(ctx, action="key", keys="+")
    assert pg.calls == [("press", "+")] and "key: +" in result.text
