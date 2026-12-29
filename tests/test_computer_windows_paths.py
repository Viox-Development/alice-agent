"""Windows-only paths of the computer tool, run on every system with a fake windll: the desktop-wide emergency
corners, Unicode typing through SendInput and game keys sent as hardware scan codes."""

from __future__ import annotations

import ctypes
import sys
import types
from types import SimpleNamespace

import pytest

from alice.tools import computer
from alice.tools.base import ToolError

# conftest swaps send_unicode for a fake so no test types into the real window; these tests fake windll instead
# and put the real function back.
REAL_SEND_UNICODE = computer.send_unicode


class User32:
    def __init__(self, metrics=None):
        self.metrics = metrics or {}
        self.sent: list = []
        self.mapped: list = []

    def GetSystemMetrics(self, index):  # noqa: N802 - Windows API name
        return self.metrics.get(index, 0)

    def MapVirtualKeyW(self, vk, kind):  # noqa: N802
        self.mapped.append((vk, kind))
        return vk + 1000

    def SendInput(self, count, ref, size):  # noqa: N802
        events = ref._obj
        if count == 1:
            ki = events.u.ki
            self.sent.append((ki.wVk, ki.wScan, ki.dwFlags))
        else:
            self.sent.append([(e.ki.wVk, e.ki.wScan, e.ki.dwFlags) for e in events])
        return count


@pytest.fixture
def user32(monkeypatch):
    u = User32()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=u), raising=False)
    monkeypatch.setattr(computer.sys, "platform", "win32")
    monkeypatch.setattr(computer.time, "sleep", lambda s: None)
    monkeypatch.setattr(computer, "send_unicode", REAL_SEND_UNICODE)
    return u


# _desktop_corners and _pyautogui


def test_desktop_corners_cover_every_monitor(user32):
    user32.metrics = {76: -1920, 77: -200, 78: 3840, 79: 1280}
    assert computer._desktop_corners() == [(-1920, -200), (-1920, 1079), (1919, -200), (1919, 1079)]


def test_desktop_corners_empty_when_windows_reports_no_size(user32):
    user32.metrics = {76: 0, 77: 0, 78: 0, 79: 1080}
    assert computer._desktop_corners() == []


def test_desktop_corners_without_windll(monkeypatch):
    monkeypatch.delattr(ctypes, "windll", raising=False)
    monkeypatch.setattr(computer.sys, "platform", "win32")
    assert computer._desktop_corners() == []


def test_desktop_corners_outside_windows(monkeypatch):
    monkeypatch.setattr(computer.sys, "platform", "linux")
    assert computer._desktop_corners() == []


def test_pyautogui_uses_the_desktop_corners_as_failsafe_points(monkeypatch):
    fake = types.ModuleType("pyautogui")
    fake.FAILSAFE_POINTS = [(0, 0)]
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)
    monkeypatch.setattr(computer, "_desktop_corners", lambda: [(-5, 0), (9, 9)])
    pg = computer._pyautogui()
    assert pg is fake and fake.FAILSAFE is True and fake.PAUSE == 0.05
    assert fake.FAILSAFE_POINTS == [(-5, 0), (9, 9)]


def test_pyautogui_keeps_its_own_corners_when_none_are_found(monkeypatch):
    fake = types.ModuleType("pyautogui")
    fake.FAILSAFE_POINTS = [(0, 0)]
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)
    monkeypatch.setattr(computer, "_desktop_corners", lambda: [])
    assert computer._pyautogui().FAILSAFE_POINTS == [(0, 0)]


# send_unicode


def test_send_unicode_sends_a_down_and_up_event_per_character(user32):
    assert computer.send_unicode("*ş") is True
    assert user32.sent == [
        [(0, ord("*"), 0x0004), (0, ord("*"), 0x0006)],
        [(0, ord("ş"), 0x0004), (0, ord("ş"), 0x0006)],
    ]


def test_send_unicode_with_empty_text_sends_nothing(user32):
    assert computer.send_unicode("") is True and user32.sent == []


def test_type_text_sends_symbols_as_unicode_on_windows(user32, monkeypatch):
    written = []
    pg = SimpleNamespace(write=lambda text, interval: written.append(text))
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    computer.type_text("1234*5678=")
    assert written == [] and len(user32.sent) == len("1234*5678=")
    computer.type_text("abc 123")
    assert written == ["abc 123"]


# press_keys_game with scan codes


@pytest.fixture
def scancodes(user32, monkeypatch):
    win = types.ModuleType("pyautogui._pyautogui_win")
    win.keyboardMapping = {
        "w": 0x57,
        "shift": 0x10,
        "ctrl": 0x11,
        "enter": 0x0D,
        "up": 0x26,
        "escape": 0x1B,
        "delete": 0x2E,
        "win": 0x5B,
        "a": 0x141,
    }
    pkg = types.ModuleType("pyautogui")
    pkg._pyautogui_win = win
    monkeypatch.setitem(sys.modules, "pyautogui", pkg)
    monkeypatch.setitem(sys.modules, "pyautogui._pyautogui_win", win)
    monkeypatch.setattr(computer, "SCANCODES", True)
    sleeps = []
    monkeypatch.setattr(computer.time, "sleep", sleeps.append)
    user32.sleeps = sleeps
    return user32


def test_game_keys_go_down_in_order_and_up_in_reverse(scancodes):
    computer.press_keys_game("Shift + W")
    assert scancodes.sent == [
        (0, 0x10 + 1000, 0x0008),
        (0, 0x57 + 1000, 0x0008),
        (0, 0x57 + 1000, 0x000A),
        (0, 0x10 + 1000, 0x000A),
    ]
    assert scancodes.mapped == [(0x10, 0), (0x57, 0), (0x57, 0), (0x10, 0)]
    assert scancodes.sleeps == [0.06]


def test_game_keys_aliases_and_extended_keys(scancodes):
    computer.press_keys_game("control+return+esc+del+windows+up")
    downs = [flags for _, _, flags in scancodes.sent[:6]]
    assert downs == [0x0008, 0x0008, 0x0008, 0x0009, 0x0009, 0x0009]  # delete, win and up are extended


def test_game_keys_use_the_low_byte_of_a_mapping_with_shift_bits(scancodes):
    computer.press_keys_game("a")
    assert scancodes.mapped[0] == (0x41, 0)


@pytest.mark.parametrize(("seconds", "held"), [(2, 2.0), (0.001, 0.03), (60, 60.0), (90, 60.0), ("1.5", 1.5)])
def test_game_keys_hold_for_the_given_time_within_limits(seconds, held, scancodes):
    computer.press_keys_game("w", seconds)
    assert sum(scancodes.sleeps) == pytest.approx(held)  # in pieces: a key that is held repeats itself


def test_game_keys_are_released_even_when_waiting_fails(scancodes, monkeypatch):
    def interrupted(s):
        raise KeyboardInterrupt

    monkeypatch.setattr(computer.time, "sleep", interrupted)
    with pytest.raises(KeyboardInterrupt):
        computer.press_keys_game("shift+w", 3)
    assert [flags for _, _, flags in scancodes.sent] == [0x0008, 0x0008, 0x000A, 0x000A]


@pytest.mark.parametrize("keys", ["", "   "])
def test_game_keys_need_a_key(keys, scancodes):
    with pytest.raises(ToolError, match="no key given"):
        computer.press_keys_game(keys)
    assert scancodes.sent == []


def test_game_keys_reject_an_unknown_key_before_pressing_anything(scancodes):
    with pytest.raises(ToolError, match="unknown key: zz"):
        computer.press_keys_game("shift+zz")
    assert scancodes.sent == []


def test_game_keys_outside_windows_use_pyautogui(monkeypatch):
    monkeypatch.setattr(computer, "SCANCODES", False)
    calls = []
    monkeypatch.setattr(computer, "press_keys", lambda keys: calls.append(("press", keys)))
    monkeypatch.setattr(computer, "hold_keys", lambda keys, s: calls.append(("hold", keys, s)))
    computer.press_keys_game("w")
    computer.press_keys_game("w", 2)
    assert calls == [("press", "w"), ("hold", "w", 2)]


def test_send_unicode_outside_windows_leaves_typing_to_the_caller(monkeypatch):
    monkeypatch.setattr(computer.sys, "platform", "linux")
    assert REAL_SEND_UNICODE("*") is False


# _unpark_mouse


class Mouse:
    def __init__(self, at):
        self.at = at
        self.FAILSAFE = True
        self.FAILSAFE_POINTS = [(0, 0), (1919, 1079)]
        self.moves = []

    def position(self):
        return self.at

    def moveTo(self, x, y):  # noqa: N802 - pyautogui name
        self.moves.append((x, y, self.FAILSAFE))


def test_unpark_mouse_moves_a_mouse_resting_in_a_corner(monkeypatch):
    pg = Mouse((1, 1078))
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "_desktop_corners", lambda: [])
    assert computer._unpark_mouse(500, 400) is False  # (1, 1078) is not within one pixel of a corner
    pg.at = (1918, 1079)
    assert computer._unpark_mouse(500, 400) is True
    assert pg.moves == [(500, 400, False)] and pg.FAILSAFE is True


def test_unpark_mouse_turns_the_failsafe_back_on_when_moving_fails(monkeypatch):
    pg = Mouse((0, 0))

    def stuck(x, y):
        raise RuntimeError("no display")

    pg.moveTo = stuck
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    with pytest.raises(RuntimeError):
        computer._unpark_mouse(10, 10)
    assert pg.FAILSAFE is True
