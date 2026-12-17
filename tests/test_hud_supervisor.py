"""HUD supervisor (alice/hud/supervisor.py): the paths test_hud.py leaves out.

pythonw.exe on Windows, the real spawn, the background loop, a HUD that can't be started, old crashes leaving the
one-minute window, and stopping a HUD that is already gone or won't stop.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from alice import procgroup
from alice.hud import supervisor
from alice.hud.supervisor import BURST, BURST_WINDOW, CREATE_NO_WINDOW, HudSupervisor, python_exe


class Proc:
    def __init__(self, code=None, stubborn=False):
        self.code, self.stubborn = code, stubborn
        self.terminated = self.waited = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        if not self.stubborn:
            self.code = 0

    def wait(self, timeout=None):
        self.waited = True
        if self.stubborn:
            raise subprocess.TimeoutExpired("hud", timeout)
        return self.code


# ---------------------------------------------------------------- python_exe


def test_pythonw_is_used_on_windows_when_it_exists(tmp_path, monkeypatch):
    exe = tmp_path / "python.exe"
    (tmp_path / "pythonw.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(supervisor.sys, "platform", "win32")
    monkeypatch.setattr(supervisor.sys, "executable", str(exe))
    assert python_exe() == str(tmp_path / "pythonw.exe")


def test_python_is_kept_without_pythonw_or_off_windows(tmp_path, monkeypatch):
    exe = tmp_path / "Python.EXE"
    monkeypatch.setattr(supervisor.sys, "executable", str(exe))
    monkeypatch.setattr(supervisor.sys, "platform", "win32")
    assert python_exe() == str(exe)  # no pythonw.exe beside it
    (tmp_path / "pythonw.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(supervisor.sys, "platform", "linux")
    assert python_exe() == str(exe)


def test_argv_names_the_port_and_this_process(monkeypatch):
    monkeypatch.setattr(supervisor.os, "getpid", lambda: 4321)
    argv = HudSupervisor(41240, spawn=lambda a: Proc()).argv()
    assert argv[1:] == ["-m", "alice", "hud", "--port", "41240", "--parent", "4321"]


# ---------------------------------------------------------------- spawn


def run_spawn(monkeypatch, platform):
    calls = []
    monkeypatch.setattr(supervisor.sys, "platform", platform)
    monkeypatch.setattr(supervisor.subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)) or "proc")
    assert HudSupervisor._spawn(["py", "-m", "alice", "hud"]) == "proc"
    (argv, kw), = calls
    return argv, kw


def test_spawn_runs_from_the_project_root_without_a_window(monkeypatch):
    argv, kw = run_spawn(monkeypatch, "win32")
    assert argv == ["py", "-m", "alice", "hud"] and kw["creationflags"] & ~procgroup.CREATE_SUSPENDED == CREATE_NO_WINDOW
    assert Path(kw["cwd"]) == Path(supervisor.__file__).resolve().parent.parent.parent
    assert (Path(kw["cwd"]) / "alice" / "hud" / "supervisor.py").exists()
    assert kw["stdin"] is kw["stdout"] is kw["stderr"] is subprocess.DEVNULL


def test_spawn_elsewhere_has_no_window_flag(monkeypatch):
    _argv, kw = run_spawn(monkeypatch, "linux")
    assert kw["creationflags"] == 0


def test_default_spawn_is_the_real_one():
    assert HudSupervisor(1).spawn == HudSupervisor._spawn


# ---------------------------------------------------------------- check


def test_a_hud_that_cannot_start_is_tried_again(monkeypatch):
    tries = []

    def spawn(argv):
        tries.append(argv)
        if len(tries) == 1:
            raise OSError("no python")
        return Proc()

    sv = HudSupervisor(1, spawn=spawn)
    sv.check(0.0)
    assert sv.proc is None and not sv.alive()
    sv.check(1.0)
    assert len(tries) == 2 and sv.alive() and sv.restarts == 0  # nothing had crashed yet


def test_old_crashes_leave_the_one_minute_window():
    procs = []

    def spawn(argv):
        procs.append(Proc())
        return procs[-1]

    sv = HudSupervisor(1, spawn=spawn)
    for i in range(BURST - 1):
        sv.check(float(i))
        procs[-1].code = 1
    later = BURST_WINDOW + 10.0  # the first crashes are over a minute old, so they don't count toward the limit
    sv.check(later)
    procs[-1].code = 1
    sv.check(later + 1)
    assert len(procs) == BURST + 1 and sv.restarts == BURST and sv._wait_until == 0.0


# ---------------------------------------------------------------- loop and stop


def test_start_launches_now_and_keeps_watching():
    procs = []

    def spawn(argv):
        procs.append(Proc())
        return procs[-1]

    sv = HudSupervisor(1, spawn=spawn, check_every=0.01).start()
    try:
        assert len(procs) == 1 and sv._thread.is_alive()
        procs[-1].code = 1  # crash
        deadline = time.monotonic() + 5
        while len(procs) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(procs) == 2 and sv.restarts == 1
    finally:
        sv.stop()
    sv._thread.join(2)
    assert not sv._thread.is_alive() and procs[-1].terminated


def test_stop_during_a_restart_still_terminates_the_new_hud():
    entered, release = threading.Event(), threading.Event()
    procs = []

    def spawn(argv):
        entered.set()
        release.wait(5)  # the watcher thread is mid-restart when stop() comes in
        procs.append(Proc())
        return procs[-1]

    sv = HudSupervisor(1, spawn=spawn)
    watcher = threading.Thread(target=sv.check, args=(0.0,))
    watcher.start()
    assert entered.wait(5)
    stopper = threading.Thread(target=sv.stop)
    stopper.start()
    time.sleep(0.05)
    release.set()
    watcher.join(5)
    stopper.join(5)
    assert sv.proc is None and len(procs) == 1 and procs[0].terminated


def test_check_after_stop_starts_nothing():
    procs = []
    sv = HudSupervisor(1, spawn=lambda a: procs.append(Proc()) or procs[-1])
    sv.stop()
    sv.check(0.0)
    assert procs == [] and sv.proc is None


def test_stop_leaves_a_hud_that_already_exited_alone():
    p = Proc(code=0)
    sv = HudSupervisor(1, spawn=lambda a: p)
    sv.proc = p
    sv.stop()
    assert not p.terminated and sv.proc is None


def test_stop_without_a_hud():
    sv = HudSupervisor(1, spawn=lambda a: Proc())
    sv.stop()
    assert sv.proc is None and sv._stop.is_set()


def test_stop_does_not_wait_on_a_hud_that_will_not_stop():
    p = Proc(stubborn=True)
    sv = HudSupervisor(1, spawn=lambda a: p)
    sv.check(0.0)
    sv.stop()
    assert p.terminated and p.waited and sv.proc is None
