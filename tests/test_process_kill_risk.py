"""process_kill: names the run strips, closing ALICE by name, and the kill paths that still need a test."""

from __future__ import annotations

import os
import subprocess
from types import SimpleNamespace

import psutil
import pytest

from alice.tools import system
from alice.tools.base import DANGER, EXEC, ToolContext, ToolError


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=None)


@pytest.fixture
def table(monkeypatch):
    """pid -> name; ALICE is 900 (python.exe), its parent 901 (alice.exe)."""
    names = {900: "python.exe", 901: "alice.exe", 10: "notepad.exe"}

    def process(pid):
        if pid not in names:
            raise psutil.NoSuchProcess(pid)
        return SimpleNamespace(name=lambda: names[pid], pid=pid)

    monkeypatch.setattr(system.psutil, "Process", process)
    monkeypatch.setattr(os, "getpid", lambda: 900)
    monkeypatch.setattr(os, "getppid", lambda: 901)
    return names


# ------------------------------------------------------------------------------- risk
def test_spaces_around_a_protected_name_still_ask(table):
    k = system.ProcessKill()
    # Before: risk_for did not strip the name but run() did, so " explorer.exe" was EXEC and closed explorer.exe.
    assert k.risk_for({"name": " explorer.exe "}) == DANGER
    assert k.risk_for({"name": "\tLSASS.exe"}) == DANGER
    assert k.risk_for({"name": " explorer"}) == DANGER


def test_closing_alice_by_name_asks(table, monkeypatch):
    k = system.ProcessKill()
    # Before: by pid ALICE was protected, but by name every python.exe (ALICE included) closed as a plain EXEC.
    assert k.risk_for({"name": "python.exe"}) == DANGER
    assert k.risk_for({"name": "ALICE.EXE"}) == DANGER
    monkeypatch.setattr(system, "sys", SimpleNamespace(platform="win32"))
    assert k.risk_for({"name": "python"}) == DANGER  # run() adds .exe on Windows
    assert k.risk_for({"name": "notepad"}) == EXEC


def test_own_name_lookup_errors_fall_back_to_the_other_rules(monkeypatch):
    def broken(pid):
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(system.psutil, "Process", broken)
    assert system._is_own_name("python.exe", 1, 2) is False
    assert system.ProcessKill().risk_for({"name": "notepad.exe"}) == EXEC


def test_pid_that_is_not_a_number_is_decided_by_name(table):
    k = system.ProcessKill()
    assert k.risk_for({"pid": "abc", "name": "notepad.exe"}) == EXEC
    assert k.risk_for({"pid": "abc"}) == EXEC  # a target was given; run() rejects it
    assert k.risk_for({"pid": 12345}) == EXEC  # gone already: nothing to protect


# ------------------------------------------------------------------------------- run
class Proc:
    def __init__(self, pid, kill_error=None, survive=False):
        self.pid, self.kill_error, self.survive = pid, kill_error, survive
        self.info = {"name": "x.exe"}

    def terminate(self):
        pass

    def kill(self):
        if self.kill_error:
            raise self.kill_error


def _procs(monkeypatch, procs):
    monkeypatch.setattr(system.psutil, "process_iter", lambda attrs=None: iter(procs))

    calls = []

    def wait(targets, timeout=None):
        targets = list(targets)
        calls.append(timeout)
        if len(calls) == 1:  # terminate was ignored by all of them
            return [], targets
        return [], [p for p in targets if p.survive or isinstance(p.kill_error, psutil.AccessDenied)]

    monkeypatch.setattr(system.psutil, "wait_procs", wait)


def test_background_pid_goes_to_process_stop(ctx, monkeypatch):
    seen = []

    class Stop:
        def run(self, ctx, pid):
            seen.append(pid)
            return "stopped"

    monkeypatch.setattr("alice.tools.shell.ProcessStop", Stop)
    ctx.state["bg_procs"] = {77: object()}
    assert system.ProcessKill().run(ctx, pid=77) == "stopped" and seen == [77]


def test_gone_pid_is_a_clear_error(ctx, monkeypatch):
    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(system.psutil, "Process", gone)
    with pytest.raises(ToolError, match="no process running with pid 55"):
        system.ProcessKill().run(ctx, pid=55)


def test_no_target_at_all(ctx):
    with pytest.raises(ToolError, match="no matching process"):
        system.ProcessKill().run(ctx)


def test_kill_paths_after_terminate_is_ignored(ctx, monkeypatch):
    gone = Proc(1, kill_error=psutil.NoSuchProcess(1))
    denied = Proc(2, kill_error=psutil.AccessDenied(2))
    stuck = Proc(3, survive=True)
    _procs(monkeypatch, [gone, denied, stuck])
    r = system.ProcessKill().run(ctx, name="x.exe")
    lines = r.text.splitlines()
    assert lines[0] == "terminated: 1"
    assert lines[1].startswith("2: could not close it (") and lines[2] == "3: could not close it (still running)"
    assert not r.is_error


def test_terminate_that_says_the_process_is_gone_counts_as_closed(ctx, monkeypatch):
    class Gone(Proc):
        def terminate(self):
            raise psutil.NoSuchProcess(self.pid)

    _procs(monkeypatch, [Gone(4)])
    assert system.ProcessKill().run(ctx, name="x.exe").text == "terminated: 4"


# ------------------------------------------------------------------------------- GPU
def test_gpu_tool_error_still_gives_a_report(monkeypatch):
    def hang(*a, **k):
        raise subprocess.TimeoutExpired("nvidia-smi", 5)

    monkeypatch.setattr(system.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(system.subprocess, "run", hang)
    assert system._gpu() == "bilinmiyor"
