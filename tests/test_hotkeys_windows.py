"""The Windows paths of alice/hotkeys.py (RegisterHotKey loop, push-to-talk poller), with a fake user32/kernel32.

They run on every platform: ctypes.windll and ctypes.wintypes are replaced, so nothing touches the real keyboard."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import types

import pytest

from alice import hotkeys


class FakeMSG(ctypes.Structure):
    _fields_ = [("message", ctypes.c_uint), ("wParam", ctypes.c_size_t)]
    made: list = []

    def __init__(self):
        super().__init__()
        FakeMSG.made.append(self)


class FakeUser32:
    def __init__(self, refuse=(), messages=()):
        self.refuse, self.messages = set(refuse), list(messages)
        self.registered: dict[int, tuple[int, int]] = {}
        self.unregistered: list[int] = []
        self.posted: list[tuple] = []

    def RegisterHotKey(self, hwnd, i, mods, vk):  # noqa: N802
        if vk in self.refuse:
            return 0
        self.registered[i] = (mods, vk)
        return 1

    down: tuple = ()  # keys held

    def GetAsyncKeyState(self, vk):  # noqa: N802
        return -32768 if vk in self.down else 0

    def UnregisterHotKey(self, hwnd, i):  # noqa: N802
        self.unregistered.append(i)
        return 1

    def GetMessageW(self, pmsg, hwnd, lo, hi):  # noqa: N802
        if not self.messages:
            return 0  # WM_QUIT
        msg = FakeMSG.made[-1]
        msg.message, msg.wParam = self.messages.pop(0)
        return 1

    def PostThreadMessageW(self, tid, msg, w, lp):  # noqa: N802
        self.posted.append((tid, msg))
        return 1


@pytest.fixture
def windll(monkeypatch):
    def install(user32=None, kernel32=None):
        fake = types.SimpleNamespace(user32=user32 or FakeUser32(),
                                     kernel32=kernel32 or types.SimpleNamespace(GetCurrentThreadId=lambda: 4242))
        monkeypatch.setattr(ctypes, "windll", fake, raising=False)
        wt = types.ModuleType("ctypes.wintypes")
        wt.MSG = FakeMSG
        monkeypatch.setattr(ctypes, "wintypes", wt, raising=False)
        monkeypatch.setitem(sys.modules, "ctypes.wintypes", wt)
        return fake

    FakeMSG.made.clear()
    return install


def test_win_hotkeys_register_run_actions_and_unregister_on_quit(windll):
    vk_b = ord("B")
    calls = []
    user32 = FakeUser32(refuse={vk_b}, messages=[(hotkeys.WM_HOTKEY, 1), (0x0100, 1), (hotkeys.WM_HOTKEY, 9),
                                                  (hotkeys.WM_HOTKEY, 4), (hotkeys.WM_HOTKEY, 1)])
    windll(user32)

    def boom():
        raise RuntimeError("one shortcut failed")

    mapping = {"<ctrl>+<alt>+a": lambda: calls.append("a"), "<ctrl>+b": lambda: calls.append("b"),
               "<ctrl>+<nope>": lambda: calls.append("?"), "<f13>": boom, "": lambda: calls.append("empty")}
    hk = hotkeys.WinHotkeys(mapping)
    assert list(hk.mapping) == ["<ctrl>+<alt>+a", "<ctrl>+b", "<ctrl>+<nope>", "<f13>"]  # empty combo dropped
    assert hk.start()
    hk._thread.join(5)
    assert not hk._thread.is_alive()  # GetMessageW returned 0: the loop ended
    assert hk.failed == ["<ctrl>+b", "<ctrl>+<nope>"]  # held by another program / not understood
    assert user32.registered == {1: (0x2 | 0x1 | hotkeys.MOD_NOREPEAT, ord("A")), 4: (hotkeys.MOD_NOREPEAT, 0x7C)}
    # Other messages and unknown ids are ignored; the failing action did not stop the loop.
    assert calls == ["a", "a"]
    assert sorted(user32.unregistered) == [1, 4]
    assert hk._tid == 4242
    hk.stop()
    assert user32.posted == [(4242, hotkeys.WM_QUIT)]


def test_win_hotkeys_start_is_false_when_none_registered(windll):
    windll(FakeUser32(refuse={ord("A")}))
    hk = hotkeys.WinHotkeys({"<ctrl>+a": lambda: None})
    assert not hk.start() and hk.failed == ["<ctrl>+a"]


def test_win_hotkeys_crash_before_registering_is_not_reported_as_started(windll):
    class Broken:
        def GetCurrentThreadId(self):  # noqa: N802
            raise OSError("no kernel32")

    windll(kernel32=Broken())
    hk = hotkeys.WinHotkeys({"<ctrl>+<alt>+a": lambda: None, "<ctrl>+<alt>+s": lambda: None})
    t0 = time.monotonic()
    assert not hk.start()  # used to wait 5 s for a thread that had died, then say True
    assert time.monotonic() - t0 < 4
    assert hk.failed == ["<ctrl>+<alt>+a", "<ctrl>+<alt>+s"] and hk._tid == 0
    hk.stop()  # nothing to stop: must not touch user32


def test_win_hotkeys_crash_midway_unregisters_what_it_already_held(windll):
    user32 = FakeUser32()
    real = user32.RegisterHotKey

    def register(hwnd, i, mods, vk):
        if i == 2:
            raise OSError("access violation")
        return real(hwnd, i, mods, vk)

    user32.RegisterHotKey = register
    windll(user32)
    hk = hotkeys.WinHotkeys({"<ctrl>+a": lambda: None, "<ctrl>+b": lambda: None})
    assert not hk.start()
    assert user32.unregistered == [1] and hk.failed == ["<ctrl>+a", "<ctrl>+b"]


def test_win_hotkeys_stop_before_the_thread_ran_does_nothing():
    hk = hotkeys.WinHotkeys({"<ctrl>+a": lambda: None})
    hk.stop()  # no thread id yet: no PostThreadMessageW (and no windll needed off Windows)


def test_key_poller_rejects_unknown_keys():
    with pytest.raises(ValueError, match="could not understand the key"):
        hotkeys.KeyPoller("<no_such_key>", lambda: None, lambda: None)


def test_key_poller_reports_press_and_release_and_survives_a_failing_callback(windll):
    states = iter([0, 0x8000, 0x8000, 0, 0x8001, 0])
    asked = []
    done = threading.Event()

    def state(vk):
        asked.append(vk)
        try:
            return next(states)
        except StopIteration:
            done.set()
            return 0

    windll(FakeUser32())
    ctypes.windll.user32.GetAsyncKeyState = state
    events = []

    def press():
        events.append("down")
        if events.count("down") == 1:
            raise RuntimeError("recorder busy")  # used to end the poller thread: push-to-talk stayed dead

    poller = hotkeys.KeyPoller("<f13>", press, lambda: events.append("up"), every=0.001)
    assert poller.vk == 0x7C
    poller.start()
    assert done.wait(5)
    poller.stop()
    poller._thread.join(5)
    assert not poller._thread.is_alive()
    assert events == ["down", "up", "down", "up"] and set(asked) == {0x7C}


def test_pynput_problem_reports_a_display_server_error_at_import(monkeypatch):
    import builtins

    monkeypatch.setattr(hotkeys.sys, "platform", "darwin")  # no Wayland/DISPLAY checks off Linux
    monkeypatch.delitem(sys.modules, "pynput", raising=False)
    monkeypatch.delitem(sys.modules, "pynput.keyboard", raising=False)
    real = builtins.__import__

    def imp(name, *a, **k):
        if name.startswith("pynput"):
            raise RuntimeError("cannot connect to the display server")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", imp)
    assert "cannot connect to the display server" in hotkeys.pynput_problem()


class Turkish(FakeUser32):
    """A keyboard on which AltGr is held (Windows says: left Ctrl and right Alt)."""

    down = (0xA2, 0xA5)
    altgr = {ord(" "): " ", ord("A"): "æ"}

    def GetForegroundWindow(self):  # noqa: N802
        return 7

    def GetWindowThreadProcessId(self, hwnd, p):  # noqa: N802
        return 8

    def GetKeyboardLayout(self, tid):  # noqa: N802
        return 0x041F041F

    def VkKeyScanExW(self, ch, layout):  # noqa: N802
        return 0x0651 if self.altgr and ch == ord("@") else -1 if not self.altgr else 0x0141

    def GetKeyState(self, vk):  # noqa: N802
        return 0

    def MapVirtualKeyExW(self, vk, kind, layout):  # noqa: N802
        return 57

    def ToUnicodeEx(self, vk, scan, keys, out, size, flags, layout):  # noqa: N802
        out.value = self.altgr.get(vk, "")
        return len(out.value)


@pytest.mark.parametrize("held, altgr, opened, typed", [
    ((0xA2, 0xA5), True, [], [" "]),  # AltGr+Space, right after "#"
    ((0xA2, 0xA4), True, ["live"], []),  # Ctrl+Alt+Space
    ((0xA3, 0xA5), True, ["live"], []),  # the right Ctrl with the right Alt: meant
    ((0xA2, 0xA5), False, ["live"], []),  # a US keyboard has no AltGr
])
def test_a_space_typed_with_altgr_down_opens_nothing_and_is_typed(windll, monkeypatch, held, altgr, opened, typed):
    user32 = Turkish(messages=[(hotkeys.WM_HOTKEY, 1)])
    user32.down = held
    if not altgr:
        user32.altgr = {}
    windll(user32)
    did, sent = [], []
    monkeypatch.setattr("alice.tools.computer.send_unicode", lambda t: sent.append(t) or True)
    hk = hotkeys.WinHotkeys({"<ctrl>+<alt>+<space>": lambda: did.append("live")})
    assert hk.start()
    hk._thread.join(5)
    assert (did, sent) == (opened, typed)
