"""#1198: ALICE's helpers are ordinary children in one kill-on-close job, so they end with ALICE."""

from __future__ import annotations

import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from alice import procgroup


def test_off_windows_it_is_plain_popen(monkeypatch):
    seen = []
    monkeypatch.setattr(procgroup.sys, "platform", "linux")
    monkeypatch.setattr(procgroup.subprocess, "Popen", lambda args, **kw: seen.append((args, kw)) or "proc")
    assert procgroup.popen(["x"], creationflags=8) == "proc"
    assert seen == [(["x"], {"creationflags": 8})]


def test_detached_and_breakaway_are_dropped_and_the_child_starts_suspended(monkeypatch):
    seen = []
    monkeypatch.setattr(procgroup.sys, "platform", "win32")
    monkeypatch.setattr(procgroup, "job", lambda: 1)
    monkeypatch.setattr(procgroup.subprocess, "Popen",
                        lambda args, **kw: seen.append(kw) or SimpleNamespace(_handle=None))
    procgroup.popen(["x"], creationflags=0x08 | 0x200 | 0x08000000 | 0x01000000)
    assert seen[0]["creationflags"] == 0x200 | 0x08000000 | procgroup.CREATE_SUSPENDED


def test_no_job_means_unchanged_flags(monkeypatch):
    seen = []
    monkeypatch.setattr(procgroup.sys, "platform", "win32")
    monkeypatch.setattr(procgroup, "job", lambda: None)
    monkeypatch.setattr(procgroup.subprocess, "Popen", lambda args, **kw: seen.append(kw) or "p")
    procgroup.popen(["x"], creationflags=8)
    assert seen == [{"creationflags": 8}]


def test_a_child_that_cannot_resume_is_killed(monkeypatch):
    killed, closed = [], []
    pipe = SimpleNamespace(close=lambda: closed.append(1))
    proc = SimpleNamespace(_handle=5, kill=lambda: killed.append(1), wait=lambda timeout=None: killed.append("waited"),
                           stdin=pipe, stdout=pipe, stderr=None)
    monkeypatch.setattr(procgroup.sys, "platform", "win32")
    monkeypatch.setattr(procgroup, "job", lambda: 1)
    monkeypatch.setattr(procgroup, "adopt", lambda p: True)
    monkeypatch.setattr(procgroup.subprocess, "Popen", lambda args, **kw: proc)

    def fail(handle):
        raise OSError("no")

    monkeypatch.setattr(procgroup, "_resume", fail)
    with pytest.raises(OSError):
        procgroup.popen(["x"])
    assert killed == [1, "waited"] and closed == [1, 1]  # ended, reaped, and its pipes closed at once


def test_a_child_outside_the_job_still_runs_and_is_logged(monkeypatch, caplog):
    resumed = []
    proc = SimpleNamespace(_handle=5, pid=42)
    monkeypatch.setattr(procgroup.sys, "platform", "win32")
    monkeypatch.setattr(procgroup, "job", lambda: 1)
    monkeypatch.setattr(procgroup, "adopt", lambda p: False)
    monkeypatch.setattr(procgroup, "_resume", resumed.append)
    monkeypatch.setattr(procgroup.subprocess, "Popen", lambda args, **kw: proc)
    with caplog.at_level("WARNING", logger="alice.procgroup"):
        assert procgroup.popen(["helper.exe"]) is proc
    assert resumed == [5] and "may outlive ALICE" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="ntdll is Windows-only")
def test_a_failed_resume_status_raises():
    with pytest.raises(OSError, match="NtResumeProcess failed"):
        procgroup._resume(0)  # an invalid handle: STATUS_INVALID_HANDLE, not a silent success


@pytest.mark.skipif(sys.platform != "win32", reason="Job Objects are Windows-only")
def test_real_child_is_in_the_job_and_runs(tmp_path):
    import ctypes
    import ctypes.wintypes

    w = ctypes.wintypes

    out = tmp_path / "ran.txt"
    proc = procgroup.popen([sys.executable, "-c", f"open({str(out)!r}, 'w').write('ok')"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        in_job = w.BOOL()
        k = ctypes.WinDLL("kernel32")
        k.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]
        assert k.IsProcessInJob(ctypes.c_void_p(int(proc._handle)), ctypes.c_void_p(procgroup.job()),
                                ctypes.byref(in_job))
        assert in_job.value  # in ALICE's job
        assert proc.wait(timeout=30) == 0  # and resumed: it really ran
        deadline = time.monotonic() + 5
        while not out.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert out.read_text() == "ok"
    finally:
        if proc.poll() is None:
            proc.kill()
