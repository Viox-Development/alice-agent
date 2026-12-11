"""PC control: monitor brightness over DDC/CI, listing the physical monitors, and sleep on each platform.
Win32 (user32, dxva2, powrprof), the commands and `sys.platform` are faked: nothing dims a screen or sleeps the machine."""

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


def test_brightness_reads_every_ddc_monitor(windows, monkeypatch):
    dx = Dxva2({11: (30, 100), 12: (40, 80), 13: (7, 0)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell U2720Q"), (12, ""), (13, "LG")])
    assert pc.brightness() == "1. Dell U2720Q: %30\n2. monitor: %50\n3. LG: %7"  # 40/80 is 50%; maximum 0 means 100
    assert [(h, code) for h, code, _kind in dx.reads] == [(11, pc.VCP_BRIGHTNESS), (12, 0x10), (13, 0x10)]
    assert dx.sets == [] and dx.destroyed == [11, 12, 13]  # the handles are always released


def test_brightness_sets_one_monitor_scaled_to_its_maximum(windows, monkeypatch):
    dx = Dxva2({11: (30, 100), 12: (40, 80)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell"), (12, "Samsung")])
    assert pc.brightness(25, monitor=2) == "2. Samsung: %25"
    assert dx.sets == [(12, pc.VCP_BRIGHTNESS, 20)]  # 25% of 80
    assert [h for h, *_ in dx.reads] == [12] and dx.destroyed == [11, 12]
    assert pc.brightness(60) == "1. Dell: %60\n2. Samsung: %60"
    assert dx.sets[-2:] == [(11, 0x10, 60), (12, 0x10, 48)]


@pytest.mark.parametrize("asked,sent", [(150, 100), (-20, 0), (99.6, 99), ("35", 35)])
def test_brightness_out_of_range_levels_are_clamped(windows, monkeypatch, asked, sent):
    dx = Dxva2({11: (50, 100)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell")])
    assert pc.brightness(asked) == f"1. Dell: %{sent}"
    assert dx.sets == [(11, 0x10, sent)]


def test_brightness_skips_monitors_that_dont_answer(windows, monkeypatch):
    dx = Dxva2({11: (50, 100), 12: (20, 100)}, writable={12}, fail_read={11})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "TV"), (12, "Dell")])
    assert pc.brightness() == "2. Dell: %20"
    dx.fail_read.clear()
    assert pc.brightness(70) == "2. Dell: %70"  # the TV refused the set: it isn't reported as changed
    assert [h for h, *_ in dx.sets] == [11, 12]


def test_brightness_falls_back_to_the_built_in_screen_without_ddc_monitors(windows, monkeypatch):
    dx = Dxva2()
    windows(dxva2=dx)
    _monitors(monkeypatch, [])
    seen = []
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: seen.append(cmd) or _done(cmd, "65\r\n"))
    assert pc.brightness() == "built-in screen 65%"
    assert seen[-1][:3] == ["powershell", "-NoProfile", "-Command"] and "CurrentBrightness" in seen[-1][-1]
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: seen.append(cmd) or _done(cmd, "ok"))
    assert pc.brightness(140) == "built-in screen 100%" and "[byte]100" in seen[-1][-1]


def test_brightness_for_a_listed_monitor_without_ddc(windows, monkeypatch):
    dx = Dxva2({12: (50, 100)})  # handle 11 is listed but answers no DDC/CI read (a laptop's own panel)
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Generic PnP Monitor"), (12, "Dell")])
    seen = []
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: seen.append(cmd) or _done(cmd, "", "", 1))
    with pytest.raises(RuntimeError, match="DDC/CI"):
        pc.brightness(40, monitor=1)
    # The DDC/CI monitor is never touched; the request goes on to the built-in screen (WMI), which fails here.
    assert dx.sets == [] and dx.destroyed == [11, 12]
    assert "[byte]40" in seen[-1][-1]


def test_brightness_releases_the_monitors_when_a_call_fails(windows, monkeypatch):
    class Broken(Dxva2):
        def GetVCPFeatureAndVCPFeatureReply(self, *a):
            raise OSError("driver error")

    dx = Broken({11: (50, 100)})
    windows(dxva2=dx)
    _monitors(monkeypatch, [(11, "Dell"), (12, "LG")])
    with pytest.raises(OSError, match="driver error"):
        pc.brightness()
    assert dx.destroyed == [11, 12]


# --------------------------------------------------------------------------------------- physical monitors list


def test_physical_monitors_lists_ddc_monitors_of_each_display(windows, monkeypatch):
    # The callback type is WINFUNCTYPE on Windows; elsewhere the same signature works with CFUNCTYPE.
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    counts = {101: 2, 102: 0, 103: 1, 104: 1}
    descs = {101: ["Dell U2720Q", "Dell P2419H"], 104: ["LG 27GL850"]}

    class User32:
        def EnumDisplayMonitors(self, hdc, clip, cb, data):
            assert hdc is None and clip is None and data == 0
            for h in counts:
                assert cb(h, None, None, 0)

    class Dx:
        def GetNumberOfPhysicalMonitorsFromHMONITOR(self, h, n):
            n._obj.value = counts[h]
            return 1 if h != 102 else 0

        def GetPhysicalMonitorsFromHMONITOR(self, h, n, arr):
            if h == 103:
                return 0  # the display answered the count but not the list
            assert n == len(arr) == counts[h]
            for i, d in enumerate(descs[h]):
                arr[i].handle, arr[i].desc = h * 10 + i, d
            return 1

    windows(user32=User32(), dxva2=Dx())
    assert pc._physical_monitors() == [(1010, "Dell U2720Q"), (1011, "Dell P2419H"), (1040, "LG 27GL850")]


def test_physical_monitors_without_displays(windows, monkeypatch):
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    windows(user32=NS(EnumDisplayMonitors=lambda *a: 1), dxva2=NS())
    assert pc._physical_monitors() == []


def test_release_destroys_each_handle(windows):
    dx = Dxva2()
    windows(dxva2=dx)
    pc._release([(1, "a"), (2, "b")])
    pc._release([])
    assert dx.destroyed == [1, 2]


# ------------------------------------------------------------------------------------------------------ suspend


class Powrprof:
    def __init__(self, ok=1):
        self.ok, self.calls = ok, []

    def SetSuspendState(self, hibernate, force, wake_events_off):
        self.calls.append((hibernate, force, wake_events_off))
        return self.ok


def test_suspend_on_windows_asks_powrprof(windows):
    pp = Powrprof()
    windows(powrprof=pp)
    assert pc.suspend() == "going to sleep"
    assert pc.suspend(hibernate=True) == "hibernating"
    assert pp.calls == [(False, True, False), (True, True, False)]
    assert windows.commands == []  # no shutdown or rundll32 command is started


def test_suspend_on_windows_reports_a_refusal(windows):
    windows(powrprof=Powrprof(ok=0))
    with pytest.raises(RuntimeError, match=r"^Windows refused the sleep request$"):
        pc.suspend()
    with pytest.raises(RuntimeError, match="hibernation may be off: powercfg /hibernate on"):
        pc.suspend(hibernate=True)


def test_suspend_on_linux_uses_systemctl(monkeypatch):
    monkeypatch.setattr(pc.sys, "platform", "linux")
    monkeypatch.setattr(pc.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "systemctl" else None)
    monkeypatch.setattr(ctypes, "windll", NS(), raising=False)  # any Win32 call would fail
    calls = []
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: calls.append(cmd) or _done(cmd))
    assert pc.suspend() == "going to sleep" and pc.suspend(True) == "hibernating"
    assert calls == [["/usr/bin/systemctl", "suspend"], ["/usr/bin/systemctl", "hibernate"]]
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: _done(cmd, "", "", 1))
    with pytest.raises(RuntimeError, match=r"swap or a kernel setting.*exit code 1"):
        pc.suspend(True)
    monkeypatch.setattr(pc.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="systemctl not found: install systemd"):
        pc.suspend()


def test_suspend_on_macos_uses_pmset_and_never_hibernates(monkeypatch):
    monkeypatch.setattr(pc.sys, "platform", "darwin")
    monkeypatch.setattr(pc.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: calls.append(cmd) or _done(cmd))
    assert pc.suspend() == "going to sleep" and calls == [["/usr/bin/pmset", "sleepnow"]]
    with pytest.raises(RuntimeError, match="macOS can't hibernate on request"):
        pc.suspend(hibernate=True)
    assert len(calls) == 1
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: _done(cmd, "", "not allowed", 1))
    with pytest.raises(RuntimeError, match="could not start sleep: not allowed"):
        pc.suspend()


def test_suspend_on_another_system_is_explained(monkeypatch):
    monkeypatch.setattr(pc.sys, "platform", "freebsd14")
    monkeypatch.setattr(pc, "run", lambda cmd, timeout=15: pytest.fail("nothing may run"))
    with pytest.raises(RuntimeError, match="only works on Windows, Linux and macOS"):
        pc.suspend()


def test_pc_tool_passes_brightness_and_sleep_through(windows, monkeypatch, tmp_path):
    from alice.config import load_config
    from alice.tools.base import ToolContext
    from alice.tools.home import PC

    dx, pp = Dxva2({11: (50, 100)}), Powrprof()
    windows(dxva2=dx, powrprof=pp)
    _monitors(monkeypatch, [(11, "Dell")])
    ctx = ToolContext(cwd=tmp_path, config=load_config())
    assert PC().run(ctx, action="brightness", level=30, monitor=1).text == "1. Dell: %30"
    assert PC().run(ctx, action="brightness").text == "1. Dell: %50"
    assert PC().run(ctx, action="sleep").text == "going to sleep" and pp.calls == [(False, True, False)]
