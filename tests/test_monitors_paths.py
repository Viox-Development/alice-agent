"""Monitor paths test_monitors.py doesn't reach: the Windows foreground window, the private working set reader and
the fast Windows process scan, plus a few Linux edge cases. Runs on fakes only, on any OS."""

from __future__ import annotations

import ctypes
from types import SimpleNamespace

import psutil
import pytest

from alice.core import monitors


@pytest.fixture(autouse=True)
def fresh_reader(monkeypatch):
    monkeypatch.setattr(monitors, "_PRIVATE_READER", False)


# --------------------------------------------------------------------------------- small helpers
def test_json_handles_empty_and_invalid_text():
    assert monitors._json(None) is None
    assert monitors._json("{bozuk") is None
    assert monitors._json('{"pid": 7}') == {"pid": 7}


def test_sway_tree_skips_junk_nodes_and_finds_window():
    tree = {
        "nodes": [{"focused": True}, {"nodes": [{"focused": True, "pid": 4242}]}],  # a focused workspace has no pid
        "floating_nodes": ["metin", None],
    }
    assert monitors._sway_focused_pid(tree) == 4242
    assert monitors._sway_focused_pid({"floating_nodes": [{"focused": True, "pid": "77"}]}) == 77
    assert monitors._sway_focused_pid({"nodes": [{"pid": 1}]}) is None


def test_gnome_pid_needs_gdbus(monkeypatch):
    monkeypatch.setattr(monitors.shutil, "which", lambda name: None)
    monkeypatch.setattr(monitors, "_run", lambda *a, **k: pytest.fail("gdbus yokken çalıştırılmamalı"))
    assert monitors._gnome_pid() is None


def test_mac_foreground_app_needs_lsappinfo(monkeypatch):
    monkeypatch.setattr(monitors.shutil, "which", lambda name: None)
    assert monitors.mac_foreground_app() is None


def test_foreground_process_on_other_unix(monkeypatch):
    monkeypatch.setattr(monitors.sys, "platform", "freebsd14")
    assert monitors.foreground_process() is None


# --------------------------------------------------------------------------------- Windows foreground
class User32:
    def __init__(self, pid):
        self.pid = pid

    def GetForegroundWindow(self):  # noqa: N802 - Win32 name
        return 99

    def GetWindowThreadProcessId(self, hwnd, ref):  # noqa: N802 - Win32 name
        assert hwnd == 99
        ref._obj.value = self.pid
        return 1


def on_windows(monkeypatch, user32):
    monkeypatch.setattr(monitors.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)


def test_foreground_process_on_windows(monkeypatch):
    on_windows(monkeypatch, User32(1234))
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(name=lambda: f"app{pid}.exe"))
    assert monitors.foreground_process() == "app1234.exe"


def test_foreground_process_on_windows_without_window(monkeypatch):
    on_windows(monkeypatch, User32(0))
    monkeypatch.setattr(psutil, "Process", lambda pid: pytest.fail("pid 0 için süreç sorulmamalı"))
    assert monitors.foreground_process() is None


def test_foreground_process_on_windows_when_process_is_gone(monkeypatch):
    on_windows(monkeypatch, User32(1234))

    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", gone)
    assert monitors.foreground_process() is None


def test_foreground_process_on_windows_without_windll(monkeypatch):
    monkeypatch.setattr(monitors.sys, "platform", "win32")
    monkeypatch.delattr(ctypes, "windll", raising=False)
    assert monitors.foreground_process() is None


# --------------------------------------------------------------------------------- private working set
class Fn:
    """A ctypes function stand-in: accepts restype/argtypes and calls the given Python function."""

    def __init__(self, impl):
        self.impl = impl

    def __call__(self, *args):
        return self.impl(*args)


class Kernel32:
    def __init__(self, private=512 * 2**20, open_ok=True, info_ok=True):
        self.private, self.open_ok, self.info_ok = private, open_ok, info_ok
        self.closed: list[int] = []
        self.opened: list[int] = []
        self.OpenProcess = Fn(self._open)
        self.CloseHandle = Fn(self.closed.append)
        self.K32GetProcessMemoryInfo = Fn(self._info)

    def _open(self, access, inherit, pid):
        self.opened.append(pid)
        assert access == 0x1000 and inherit is False
        return 77 if self.open_ok else 0

    def _info(self, handle, ref, size):
        assert handle == 77 and size == ctypes.sizeof(ref._obj)
        if not self.info_ok:
            return 0
        ref._obj.PrivateWorkingSetSize = self.private
        return 1


def with_kernel32(monkeypatch, k32):
    seen = []
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: seen.append(name) or k32, raising=False)
    return seen


def test_private_reader_reads_private_working_set(monkeypatch):
    k32 = Kernel32()
    assert with_kernel32(monkeypatch, k32) == []
    read = monitors._private_ws_reader()
    assert read is not None
    assert read(4321) == 512 * 2**20
    assert k32.opened[-1] == 4321 and k32.closed == [77, 77]  # the handle is closed after every read
    assert monitors._private_ws_reader() is read  # looked up once


def test_private_reader_none_when_unsupported(monkeypatch):
    with_kernel32(monkeypatch, Kernel32(info_ok=False))  # older Windows: no PROCESS_MEMORY_COUNTERS_EX2
    assert monitors._private_ws_reader() is None


def test_private_reader_skips_processes_it_cannot_open(monkeypatch):
    k32 = Kernel32()
    with_kernel32(monkeypatch, k32)
    read = monitors._private_ws_reader()
    assert read is not None
    k32.open_ok = False
    assert read(4) is None and k32.closed == [77]  # nothing to close
    k32.open_ok, k32.private = True, 0
    assert read(5) is None


def test_private_reader_none_off_windows(monkeypatch):
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    assert monitors._private_ws_reader() is None
    assert monitors._private_ws_reader() is None  # the failure is remembered


# --------------------------------------------------------------------------------- fast Windows process scan
class Proc:
    def __init__(self, pid, name):
        self.pid, self.info = pid, {"name": name}


def fast_scan(monkeypatch, procs, memory, times, private=None):
    monkeypatch.setattr(monitors.sys, "platform", "win32")

    def mem_info(pid):
        if isinstance(memory.get(pid), Exception):
            raise memory[pid]
        return (0, 0, memory[pid])

    cext = SimpleNamespace(proc_memory_info=mem_info, proc_times=lambda pid: times[pid])
    monkeypatch.setattr(psutil, "_psplatform", SimpleNamespace(cext=cext), raising=False)
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    monkeypatch.setattr(monitors, "_private_ws_reader", lambda: private)


def test_win_proc_stats_off_windows(monkeypatch):
    monkeypatch.setattr(monitors.sys, "platform", "linux")
    assert monitors._win_proc_stats() is None


def test_win_proc_stats_when_psutil_internals_change(monkeypatch):
    monkeypatch.setattr(monitors.sys, "platform", "win32")
    monkeypatch.setattr(psutil, "_psplatform", SimpleNamespace(cext=SimpleNamespace()), raising=False)
    assert monitors._win_proc_stats() is None


def test_win_proc_stats_uses_rss_and_skips_protected(monkeypatch):
    procs = [Proc(1, "a.exe"), Proc(2, ""), Proc(3, "korumali.exe"), Proc(4, "b.exe")]
    memory = {1: 100, 3: psutil.AccessDenied(3), 4: 400}
    fast_scan(monkeypatch, procs, memory, {1: (1.0, 0.5, 0), 4: (2.0, 2.0, 0)})
    assert monitors._win_proc_stats() == [(1, "a.exe", 100, 1.5), (4, "b.exe", 400, 4.0)]


def test_win_proc_stats_prefers_private_working_set(monkeypatch):
    procs = [Proc(1, "opera.exe"), Proc(2, "opera.exe")]
    private = {1: 50, 2: None}.get  # pid 2 could not be read privately: falls back to rss
    fast_scan(monkeypatch, procs, {1: 900, 2: 700}, {1: (0, 0, 0), 2: (0, 0, 0)}, private=private)
    assert [(pid, rss) for pid, _n, rss, _c in monitors._win_proc_stats()] == [(1, 50), (2, 700)]


def test_procs_uses_fast_scan_end_to_end(monkeypatch):
    procs = [Proc(1, "a.exe"), Proc(2, "a.exe")]
    fast_scan(monkeypatch, procs, {1: 2**20, 2: 2**20}, {1: (1.0, 0.0, 0), 2: (1.0, 0.0, 0)})
    monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: 0.0)
    monkeypatch.setattr(monitors.shutil, "which", lambda name: None)
    pc = monitors.PCMonitor(top_n=3)
    rows = pc._procs()
    assert ("pc.proc.a.exe.mem_mb", 2.0, None) in rows and pc.processes == {"a.exe"}
