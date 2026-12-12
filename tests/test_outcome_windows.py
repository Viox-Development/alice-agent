"""alice/tools/outcome.py: the Windows window list, dialog text, foreground window and UAC check behind the
post-action note, plus Watch's quiet failure paths.

user32 and ctypes are replaced with a small fake desktop (no real window is enumerated) and psutil with a fake
process list, so these run the same on Windows, Linux and macOS."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

from alice.tools import outcome


class Buf:
    def __init__(self, size=0):
        self.value = ""
        self.size = size


class FakeCtypes:
    @staticmethod
    def WINFUNCTYPE(*types):  # noqa: N802 - ctypes' own name
        return lambda fn: fn

    @staticmethod
    def create_unicode_buffer(size):
        return Buf(size)

    @staticmethod
    def byref(obj):
        return obj


class FakeWintypes:
    BOOL = HWND = LPARAM = object

    @staticmethod
    def DWORD():  # noqa: N802
        return SimpleNamespace(value=0)


class FakeUser32:
    """A desktop of windows: hwnd -> dict(title, cls, pid, visible, children)."""

    def __init__(self, wins, fg=0):
        self.wins = wins
        self.fg = fg
        self.child_calls = 0

    def _w(self, h):
        return self.wins[h]

    def IsWindowVisible(self, h):  # noqa: N802
        return self._w(h).get("visible", True)

    def GetClassNameW(self, h, buf, n):  # noqa: N802
        buf.value = self._w(h).get("cls", "")[: n - 1]

    def GetWindowTextLengthW(self, h):  # noqa: N802
        return len(self._w(h).get("title", ""))

    def GetWindowTextW(self, h, buf, n):  # noqa: N802
        assert buf.size == n  # the buffer is sized for the text and its terminator
        buf.value = self._w(h).get("title", "")[: n - 1]

    def GetWindowThreadProcessId(self, h, pid):  # noqa: N802
        pid.value = self._w(h).get("pid", 1)

    def EnumWindows(self, cb, _):  # noqa: N802
        for h, w in self.wins.items():
            if not w.get("child") and not cb(h, 0):
                break

    def EnumChildWindows(self, parent, cb, _):  # noqa: N802
        for h in self._w(parent).get("children", []):
            self.child_calls += 1
            if not cb(h, 0):
                break

    def GetForegroundWindow(self):  # noqa: N802
        return self.fg


@pytest.fixture
def desktop(monkeypatch):
    def install(wins, fg=0):
        user32 = FakeUser32(wins, fg)
        monkeypatch.setattr(outcome, "IS_WIN", True)
        monkeypatch.setattr(outcome, "_win32", lambda: (FakeCtypes, FakeWintypes, user32))
        return user32

    return install


# ------------------------------------------------------------------ windows()


def test_windows_lists_visible_top_level_windows_of_other_processes(desktop):
    me = os.getpid()
    desktop({
        1: {"title": "Opera", "cls": "Chrome_WidgetWin_1", "pid": 5},
        2: {"title": "hidden", "cls": "Notepad", "pid": 5, "visible": False},
        3: {"title": "", "cls": "Chrome_WidgetWin_1", "pid": 5},  # untitled window: skipped
        4: {"title": "", "cls": "#32770", "pid": 9},  # untitled dialog: kept
        5: {"title": "x", "cls": "tooltips_class32", "pid": 5},
        6: {"title": "Taskbar", "cls": "Shell_TrayWnd", "pid": 7},
        7: {"title": "tk", "cls": "TkTopLevel", "pid": 8},  # Tk's hidden root window
        8: {"title": "Panel", "cls": "TkTopLevel", "pid": 8},
        9: {"title": "ALICE HUD", "cls": "Chrome_WidgetWin_1", "pid": me},  # ALICE's own window
    })
    assert outcome.windows() == {
        1: {"title": "Opera", "cls": "Chrome_WidgetWin_1", "pid": 5},
        4: {"title": "", "cls": "#32770", "pid": 9},
        8: {"title": "Panel", "cls": "TkTopLevel", "pid": 8},
    }


def test_windows_skips_every_ignored_class(desktop):
    desktop({i: {"title": "t", "cls": cls, "pid": 3} for i, cls in enumerate(sorted(outcome.IGNORE_CLASSES), 1)})
    assert outcome.windows() == {}


# ------------------------------------------------------------------ dialog_text()


def test_dialog_text_reads_static_and_button_texts(desktop):
    desktop({
        10: {"title": "Hata", "cls": "#32770", "children": [11, 12, 13, 14, 15, 16]},
        11: {"child": True, "cls": "Static", "title": "Windows  'e.exe'\r\n öğesini   bulamıyor."},
        12: {"child": True, "cls": "Button", "title": "&Tamam"},
        13: {"child": True, "cls": "Button", "title": "&Tamam"},  # same text twice: once
        14: {"child": True, "cls": "Edit", "title": "not a label"},
        15: {"child": True, "cls": "Button", "title": "Gizli", "visible": False},
        16: {"child": True, "cls": "Static", "title": "   "},
    })
    assert outcome.dialog_text(10) == "Windows 'e.exe' öğesini bulamıyor. | Tamam"


def test_dialog_text_stops_reading_at_the_limit(desktop):
    long_text = "a" * (outcome.TEXT_MAX - 10)
    user32 = desktop({
        20: {"title": "Uyarı", "cls": "#32770", "children": [21, 22, 23]},
        21: {"child": True, "cls": "Static", "title": long_text},
        22: {"child": True, "cls": "Static", "title": "b" * 50},
        23: {"child": True, "cls": "Button", "title": "never read"},
    })
    text = outcome.dialog_text(20)
    assert len(text) == outcome.TEXT_MAX and text.startswith(long_text + " | bbb")
    assert user32.child_calls == 2  # the enumeration stopped once the limit was reached


# ------------------------------------------------------------------ foreground() and the non-Windows answers


def test_foreground_reads_the_foreground_window(desktop):
    desktop({}, fg=42)
    assert outcome.foreground() == 42
    desktop({}, fg=None)
    assert outcome.foreground() == 0


def test_off_windows_nothing_is_read(monkeypatch):
    monkeypatch.setattr(outcome, "IS_WIN", False)
    monkeypatch.setattr(outcome, "_win32", lambda: pytest.fail("user32 must not be loaded"))
    assert outcome.windows() == {}
    assert outcome.dialog_text(1) == ""
    assert outcome.foreground() == 0
    assert outcome.Watch(opening=True).note(sleep=lambda s: pytest.fail("must not wait")) == ""


# ------------------------------------------------------------------ uac_open()


def _procs(names):
    return SimpleNamespace(process_iter=lambda attrs: [SimpleNamespace(info={"name": n}) for n in names])


def test_uac_open_looks_for_consent_exe(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", _procs(["explorer.exe", None, "Consent.EXE"]))
    assert outcome.uac_open() is True
    monkeypatch.setitem(sys.modules, "psutil", _procs(["explorer.exe", "consentux.exe"]))
    assert outcome.uac_open() is False


def test_uac_open_is_false_when_the_process_list_cannot_be_read(monkeypatch):
    def broken(attrs):
        raise PermissionError("access denied")

    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(process_iter=broken))
    assert outcome.uac_open() is False
    monkeypatch.setitem(sys.modules, "psutil", None)  # psutil not installed: import fails
    assert outcome.uac_open() is False


# ------------------------------------------------------------------ Watch


def test_watch_with_broken_observation_still_lets_the_action_run(monkeypatch):
    def boom():
        raise OSError("EnumWindows failed")

    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "windows", boom)
    w = outcome.Watch()
    assert w.before == {} and w.uac is False
    assert w.note(sleep=lambda s: None) == ""  # the note fails quietly too


def test_watch_reports_a_new_ordinary_window_without_the_dialog_advice(monkeypatch):
    wins = {1: {"title": "Opera", "cls": "Chrome_WidgetWin_1", "pid": 5}}
    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "windows", lambda: dict(wins))
    monkeypatch.setattr(outcome, "foreground", lambda: 2)
    monkeypatch.setattr(outcome, "uac_open", lambda: False)
    monkeypatch.setattr(outcome, "dialog_text", lambda h: pytest.fail("not a dialog"))
    w = outcome.Watch(opening=True)
    slept: list[float] = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 2:  # the window shows up on the second look
            wins[2] = {"title": "Not Defteri", "cls": "Notepad", "pid": 6}

    note = w.note(sleep=sleep)
    assert slept == list(outcome.SETTLE)  # stopped waiting as soon as it appeared
    assert note == "\n\n[on screen] new window 'Not Defteri'."  # model-facing text is English
    assert "no new window appeared" not in note and "Enter/OK blindly" not in note


def test_watch_lists_at_most_four_new_windows(monkeypatch):
    wins: dict[int, dict] = {}
    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "windows", lambda: dict(wins))
    monkeypatch.setattr(outcome, "foreground", lambda: 0)
    monkeypatch.setattr(outcome, "uac_open", lambda: False)
    monkeypatch.setattr(outcome, "dialog_text", lambda h: "")
    w = outcome.Watch()
    wins.update({i: {"title": f"Pencere {i}", "cls": "#32770", "pid": 9} for i in range(1, 7)})
    note = w.note(sleep=lambda s: None)
    assert note.count("new dialog") == 4 and "Pencere 5" not in note
    assert "new dialog 'Pencere 1';" in note  # a dialog without text gets no colon


def test_watch_does_not_repeat_uac_that_was_already_open(monkeypatch):
    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "windows", lambda: {})
    monkeypatch.setattr(outcome, "foreground", lambda: 0)
    monkeypatch.setattr(outcome, "uac_open", lambda: True)
    assert outcome.Watch().note(sleep=lambda s: None) == ""


def test_watch_note_is_written_in_english(monkeypatch):
    """Tool results are model-facing and English (AGENTS.md): "[ekranda olan]" and "yeni pencere" were left over."""
    wins = {1: {"title": "Opera", "cls": "Chrome_WidgetWin_1", "pid": 5}}
    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "windows", lambda: dict(wins))
    monkeypatch.setattr(outcome, "foreground", lambda: 0)
    monkeypatch.setattr(outcome, "uac_open", lambda: False)
    monkeypatch.setattr(outcome, "dialog_text", lambda h: "File not found | OK")
    w = outcome.Watch()
    wins[2] = {"title": "Paint", "cls": "MSPaintApp", "pid": 6}
    wins[3] = {"title": "Error", "cls": "#32770", "pid": 6}
    note = w.note(sleep=lambda s: None)
    assert note.startswith("\n\n[on screen] new window 'Paint'; new dialog 'Error': File not found | OK.")
    assert "ekranda" not in note and "yeni" not in note


@pytest.mark.parametrize("title", ["Dialogflow Console", "Save dialog sample - Notepad", "dialog.py - VS Code"])
def test_watch_gives_dialog_advice_only_for_real_dialogs(title, monkeypatch):
    """The advice used to follow the word "dialog" anywhere in the note, a window title included."""
    wins: dict[int, dict] = {}
    monkeypatch.setattr(outcome, "IS_WIN", True)
    monkeypatch.setattr(outcome, "windows", lambda: dict(wins))
    monkeypatch.setattr(outcome, "foreground", lambda: 0)
    monkeypatch.setattr(outcome, "uac_open", lambda: False)
    w = outcome.Watch()
    wins[2] = {"title": title, "cls": "Chrome_WidgetWin_1", "pid": 6}
    note = w.note(sleep=lambda s: None)
    assert f"new window '{title}'" in note and "Enter/OK blindly" not in note


# ------------------------------------------------------------------ _win32()


def test_win32_hands_back_ctypes_wintypes_and_user32(monkeypatch):
    """The one place that reaches Windows: ctypes, its wintypes and user32 from ctypes.windll. Off Windows ctypes has
    no windll, so a stand-in is set for this test only."""
    import ctypes
    import ctypes.wintypes

    user32 = object()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    assert outcome._win32() == (ctypes, ctypes.wintypes, user32)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has ctypes.windll")
def test_win32_fails_off_windows_so_callers_guard_it_with_is_win():
    """Every caller checks IS_WIN first; calling it elsewhere fails instead of returning a half-working desktop."""
    with pytest.raises(AttributeError):
        outcome._win32()
