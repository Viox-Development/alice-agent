"""PC brightness on Windows: a monitor number past the last monitor is refused instead of changing the built-in screen
through WMI. dxva2, the physical monitor list and the commands are faked: nothing dims a screen."""

from __future__ import annotations

import ctypes
import subprocess
from types import SimpleNamespace as NS

import pytest

from alice.home import pc


def _done(cmd, out="", err="", code=0):
    return subprocess.CompletedProcess(cmd, code, out, err)


class Dxva2:
    """dxva2.dll: `monitors` maps a physical monitor handle to (current, maximum); `writable` handles accept a set."""

    def __init__(self, monitors=None, writable=None, fail_read=()):
        self.monitors = monitors or {}
        self.writable = set(self.monitors if writable is None else writable)
        self.fail_read = set(fail_read)
        self.reads: list = []
        self.sets: list = []
        self.destroyed: list = []

    def GetVCPFeatureAndVCPFeatureReply(self, h, code, kind, cur, mx):
        self.reads.append((h, code, kind))
        if h in self.fail_read or h not in self.monitors:
            return 0
        cur._obj.value, mx._obj.value = self.monitors[h]
        return 1

    def SetVCPFeature(self, h, code, value):
        self.sets.append((h, code, value.value))
        return 1 if h in self.writable else 0

    def DestroyPhysicalMonitor(self, h):
        self.destroyed.append(h)
        return 1


@pytest.fixture
def windows(monkeypatch):
    """Windows with fake DLLs: returns a function that installs them (and the commands pc.run would start)."""
    monkeypatch.setattr(pc.sys, "platform", "win32")
    commands: list = []

    def no_command(cmd, timeout=15):
        commands.append(cmd)
        return _done(cmd, "", "not expected", 1)

    monkeypatch.setattr(pc, "run", no_command)

    def install(**dlls):
        monkeypatch.setattr(ctypes, "windll", NS(**dlls), raising=False)

    install.commands = commands
    return install


def _monitors(monkeypatch, mons):
    monkeypatch.setattr(pc, "_physical_monitors", lambda: list(mons))


# ------------------------------------------------------------------------------------------- brightness (Windows)


# ------------------------------------------------------------------------------------------- monitor number


@pytest.mark.parametrize("monitor", [3, 7, -1])
def test_a_monitor_number_past_the_last_is_refused(windows, monkeypatch, monitor):
    dx = Dxva2({11: (50, 100), 12: (60, 100)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell"), (12, "LG")])
    with pytest.raises(RuntimeError, match=f"there is no screen {monitor}; there are 2"):
        pc.brightness(40, monitor=monitor)
    assert windows.commands == []  # the built-in screen (WMI) is not touched
    assert dx.reads == [] and dx.sets == [] and dx.destroyed == [11, 12]  # monitors still released


def test_reading_a_missing_monitor_is_refused_too(windows, monkeypatch):
    dx = Dxva2({11: (50, 100)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell")])
    with pytest.raises(RuntimeError, match="there is no screen 2; there are 1"):
        pc.brightness(monitor=2)
    assert windows.commands == [] and dx.destroyed == [11]


def test_a_listed_monitor_without_ddc_still_falls_back_to_the_built_in_screen(windows, monkeypatch):
    """A laptop's own panel is listed but doesn't speak DDC/CI: asking for it by number goes to WMI, as before."""
    dx = Dxva2({12: (60, 100)})  # handle 11 (the built-in panel) answers no DDC/CI read
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Generic PnP Monitor"), (12, "LG")])
    seen = []
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: seen.append(cmd) or _done(cmd, "ok\n"))
    assert pc.brightness(40, monitor=1) == "built-in screen 40%"
    assert "[byte]40" in seen[-1][-1] and dx.sets == [] and dx.destroyed == [11, 12]


def test_the_right_external_monitor_is_set_by_number(windows, monkeypatch):
    dx = Dxva2({11: (50, 100), 12: (60, 100)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell"), (12, "LG")])
    assert pc.brightness(30, monitor=2) == "2. LG: %30"
    assert dx.sets == [(12, pc.VCP_BRIGHTNESS, 30)] and windows.commands == []


def test_no_monitor_list_still_falls_back_to_the_built_in_screen(windows, monkeypatch):
    """Without a monitor list there is nothing to count against, so a number still goes to WMI."""
    windows(dxva2=Dxva2())
    _monitors(monkeypatch, [])
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: _done(cmd, "55\n"))
    assert pc.brightness(monitor=2) == "built-in screen 55%"
