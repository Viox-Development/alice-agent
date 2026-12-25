"""#1198: the app window is the core's child, so the core, the window and the helpers are one ALICE in Task Manager."""

from __future__ import annotations

import json
import os
import threading
import time
from types import SimpleNamespace

from alice.app import host
from alice.app.host import WindowOwner


class _Proc:
    def __init__(self):
        self.code = None
        self.terminated = False
        self.pid = 4242

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = 1


def _publish(url="http://127.0.0.1:9/?t=x", owner=True):
    host.info_path().parent.mkdir(parents=True, exist_ok=True)
    host.info_path().write_text(json.dumps({"url": url, "pid": os.getpid(), "window_owner": owner}), encoding="utf-8")


def _owner(monkeypatch, focused=None):
    started = []

    def popen(argv, **kw):
        started.append((argv, kw))
        return _Proc()

    from alice import winident

    def focus(title, owner=None):
        if owner is None or not owner(4242):
            return False  # no stray ALICE window of this home
        (focused if focused is not None else []).append(title)
        return True

    monkeypatch.setattr(winident, "focus_window", focus)
    return WindowOwner(SimpleNamespace(), popen=popen), started


def test_open_starts_the_window_as_a_child_once(monkeypatch):
    _publish()
    focused: list = []
    owner, started = _owner(monkeypatch, focused)
    first, second = owner.open(), owner.open()
    assert first and second
    assert len(started) == 1  # the second request brings the open window forward instead of a second window
    argv, kw = started[0]
    assert argv[-4:] == ["-m", "alice", "app", "--child"]
    assert "creationflags" not in kw  # a plain child: not detached, not in the helpers' job
    assert focused == ["ALICE"]


def test_the_named_launcher_is_used_when_there_is_one(monkeypatch, tmp_path):
    from alice import winlauncher

    monkeypatch.setattr(winlauncher, "path", lambda role: tmp_path / "alice-app.exe" if role == "app" else None)
    assert host.window_argv()[0] == str(tmp_path / "alice-app.exe")


def test_before_the_app_is_up_the_window_waits_for_it(monkeypatch):
    owner, started = _owner(monkeypatch)
    ok = owner.open()
    assert ok and started == []  # no app.json yet
    assert owner._want


def test_a_closed_window_is_opened_again(monkeypatch):
    _publish()
    owner, started = _owner(monkeypatch)
    owner.open()
    owner.proc.code = 0  # the user closed it
    owner.open()
    assert len(started) == 2


def test_close_ends_the_window_for_a_restart(monkeypatch):
    _publish()
    owner, _started = _owner(monkeypatch)
    ok = owner.close()
    assert ok is False
    owner.open()
    ok = owner.close()
    assert ok is True and owner.proc.terminated


def test_the_request_file_is_answered(monkeypatch):
    _publish()
    owner, started = _owner(monkeypatch)
    monkeypatch.setattr(WindowOwner, "POLL", 0.02)
    owner.start()
    try:
        assert host.OWNER is owner
        ok = []
        t = threading.Thread(target=lambda: ok.append(host.request_window(wait=5)))
        t.start()
        t.join(10)
        assert ok == [True] and not host.window_request_path().exists()
        deadline = time.monotonic() + 5
        while not started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(started) == 1
    finally:
        owner.stop()


def test_a_request_nobody_takes_is_withdrawn(monkeypatch):
    _publish()
    ok = host.request_window(wait=0.2)
    assert ok is False
    assert not host.window_request_path().exists()  # a core started later must not open a window from it


def test_no_core_no_request():
    ok = host.request_window(wait=0.1)
    assert ok is False
    assert not host.window_request_path().exists()


def test_a_core_started_for_the_window_opens_it_when_the_app_is_up(monkeypatch):
    monkeypatch.setenv(host.OPEN_WINDOW_ENV, "1")
    owner, started = _owner(monkeypatch)
    assert os.environ.get(host.OPEN_WINDOW_ENV) is None  # read once, not passed to the window or a restart
    monkeypatch.setattr(WindowOwner, "POLL", 0.02)
    owner.start()
    try:
        time.sleep(0.1)
        assert started == []  # the app isn't published yet
        _publish()
        deadline = time.monotonic() + 5
        while not started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(started) == 1
    finally:
        owner.stop()


def test_start_detached_passes_the_window_request(monkeypatch, tmp_path):
    import subprocess

    from alice import runtime, winlauncher
    from alice.core import service

    seen = []
    monkeypatch.setattr(service, "read_state", lambda: {})
    monkeypatch.setattr(runtime, "python", lambda: tmp_path / "pythonw.exe")
    monkeypatch.setattr(winlauncher, "path", lambda role: tmp_path / "alice-core.exe" if role == "core" else None)
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: seen.append((argv, kw)))
    monkeypatch.setenv(host.OPEN_WINDOW_ENV, "1")  # inherited from somewhere: must not leak into a plain start
    assert service.start_detached() is True
    assert seen[0][0][0] == str(tmp_path / "alice-core.exe")  # named "ALICE core"
    assert host.OPEN_WINDOW_ENV not in seen[0][1]["env"]
    assert service.start_detached(open_window=True) is True
    assert seen[1][1]["env"][host.OPEN_WINDOW_ENV] == "1"


def test_a_restart_hands_the_window_over_to_the_new_core(monkeypatch):
    from alice import updater
    from alice.core import service

    _publish()
    owner, _started = _owner(monkeypatch)
    owner.open()
    monkeypatch.setattr(host, "OWNER", owner)
    restarted = []
    monkeypatch.setattr(updater, "restart", lambda argv, env=None, **k: restarted.append(env))
    service.Core._restart_process(SimpleNamespace(store=SimpleNamespace(add_event=lambda *a, **k: None)))  # type: ignore[arg-type]
    # this core doesn't end its window: the new one does, once its own window started (if it never comes up, the
    # old window stays and can revive it)
    assert not owner.proc.terminated
    assert restarted == [{"ALICE_RESTARTED": "1", host.OPEN_WINDOW_ENV: "1", host.REPLACE_WINDOW_ENV: "4242"}]


def test_the_new_core_opens_its_window_then_ends_the_old_one(monkeypatch):
    import psutil

    monkeypatch.setenv(host.OPEN_WINDOW_ENV, "1")
    monkeypatch.setenv(host.REPLACE_WINDOW_ENV, "777")
    owner, started = _owner(monkeypatch)
    assert os.environ.get(host.REPLACE_WINDOW_ENV) is None
    ended = []
    monkeypatch.setattr(host, "same_home_window", lambda pid: pid == 777)
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(terminate=lambda: ended.append(pid)))
    _publish(url="http://old/")  # still the previous core's address (another pid)
    host.info_path().write_text(json.dumps({"url": "http://old/", "pid": 1, "window_owner": True}))
    owner._step()
    assert started == [] and ended == []  # not on the old address
    _publish()  # ours now
    owner._step()
    assert len(started) == 1 and ended == [777]
    owner._step()
    assert len(started) == 1  # once


def test_a_restart_without_a_window_opens_none(monkeypatch):
    from alice import updater
    from alice.core import service

    restarted = []
    monkeypatch.setattr(updater, "restart", lambda argv, env=None, spawned=None, **k: restarted.append(env))
    service.Core._restart_process(SimpleNamespace(store=SimpleNamespace(add_event=lambda *a, **k: None)))  # type: ignore[arg-type]
    assert restarted == [{"ALICE_RESTARTED": "1"}]


def test_a_window_left_by_a_crashed_core_is_brought_forward_not_doubled(monkeypatch):
    _publish()
    owner, started = _owner(monkeypatch)
    from alice import winident

    asked = []
    monkeypatch.setattr(winident, "focus_window", lambda title, owner=None: asked.append(owner) or owner is not None)
    ok = owner.open()
    assert ok is True and started == []
    assert asked == [host.same_home_window]


def test_same_home_window_checks_the_command_and_the_home(monkeypatch, tmp_path):
    import psutil

    class P:
        def __init__(self, cmd, home):
            self._cmd, self._home = cmd, home

        def cmdline(self):
            return self._cmd

        def environ(self):
            return {"ALICE_HOME": self._home} if self._home else {}

    procs = {1: P(["alice-app.exe", "-m", "alice", "app", "--child"], str(host.alice_home())),
             2: P(["alice-app.exe", "-m", "alice", "app"], str(tmp_path / "other")),
             3: P(["notepad.exe"], str(host.alice_home()))}
    monkeypatch.setattr(psutil, "Process", lambda pid: procs[pid])
    assert host.same_home_window(1) and not host.same_home_window(2) and not host.same_home_window(3)
    assert not host.same_home_window(99)  # KeyError: unreadable, not ours


def test_if_alice_exe_cannot_start_pythonw_opens_the_window(monkeypatch, tmp_path):
    from alice import runtime, winident, winlauncher

    _publish()
    tried = []

    def popen(argv, **kw):
        tried.append(argv[0])
        if argv[0].endswith("alice-app.exe"):
            raise PermissionError("quarantined")
        return _Proc()

    monkeypatch.setattr(winident, "focus_window", lambda title, owner=None: False)
    monkeypatch.setattr(winlauncher, "path", lambda role: tmp_path / "alice-app.exe")
    monkeypatch.setattr(runtime, "python", lambda: tmp_path / "pythonw.exe")
    owner = WindowOwner(SimpleNamespace(), popen=popen)
    ok = owner.open()
    assert ok is True
    assert tried == [str(tmp_path / "alice-app.exe"), str(tmp_path / "pythonw.exe")]


def test_a_request_the_core_cannot_serve_is_not_acknowledged(monkeypatch):
    from alice import winident

    _publish()
    monkeypatch.setattr(winident, "focus_window", lambda title, owner=None: False)

    def popen(argv, **kw):
        raise OSError("no")

    owner = WindowOwner(SimpleNamespace(), popen=popen)
    monkeypatch.setattr(WindowOwner, "POLL", 0.02)
    owner.start()
    try:
        ok = host.request_window(wait=0.5)
        assert ok is False  # `alice app` then opens the window the old way
        assert not host.window_request_path().exists()
    finally:
        owner.stop()


def test_focus_prefers_the_cores_own_window(monkeypatch):
    from alice import winident

    _publish()
    owner, _started = _owner(monkeypatch)
    owner.open()
    owner.proc.pid = 4321
    seen = []
    monkeypatch.setattr(winident, "focus_window", lambda title, owner=None: seen.append(owner(4321)) or True)
    owner.open()
    assert seen == [True]  # only the child's pid matches


def test_an_old_core_is_not_asked_at_all(monkeypatch):
    _publish(owner=False)  # app.json without the flag: a core from before #1198
    t = time.monotonic()
    ok = host.request_window(wait=5)
    assert ok is False and time.monotonic() - t < 1
    assert not host.window_request_path().exists()


def test_a_request_claimed_at_the_last_moment_waits_for_the_answer(monkeypatch):
    _publish()
    req, taken = host.window_request_path(), host.taken_path()
    clock = iter([0.0, 0.0, 99.0, 99.0, 99.0, 99.0, 99.0])
    steps = []

    def sleep(s):
        steps.append(1)
        if len(steps) == 1:
            req.replace(taken)  # the core claims it just as we time out
        elif taken.exists():
            taken.unlink()  # and answers: the window is starting

    monkeypatch.setattr(host.time, "sleep", sleep)
    monkeypatch.setattr(host.time, "monotonic", lambda: next(clock, 99.0))
    ok = host.request_window(wait=1)
    assert ok is True


def test_a_claimed_request_the_core_could_not_serve_is_false(monkeypatch):
    _publish()
    req, taken = host.window_request_path(), host.taken_path()

    def sleep(s):
        if req.exists():
            req.replace(taken)
        elif taken.exists():
            taken.replace(host.failed_path())

    monkeypatch.setattr(host.time, "sleep", sleep)
    ok = host.request_window(wait=5)
    assert ok is False
    assert not host.failed_path().exists()


def test_leftovers_of_an_earlier_core_are_cleared_and_a_stale_claim_ignored(monkeypatch):
    import os as _os

    _publish()
    for f in (host.window_request_path(), host.taken_path(), host.failed_path()):
        f.write_text("1")
    owner, _started = _owner(monkeypatch)
    owner.start()
    owner.stop()
    assert not any(f.exists() for f in (host.window_request_path(), host.taken_path(), host.failed_path()))
    host.taken_path().write_text("1")
    old = time.time() - 120
    _os.utime(host.taken_path(), (old, old))
    ok = host.request_window(wait=0.2)
    assert ok is False  # no core polling here; the stale claim doesn't make it wait 15 s
    assert not host.taken_path().exists()


def test_a_claim_never_answered_gives_up(monkeypatch):
    _publish()
    req, taken = host.window_request_path(), host.taken_path()
    monkeypatch.setattr(host, "CLAIMED_WAIT", 0.3)

    def sleep(s):
        if req.exists():
            req.replace(taken)  # claimed, then the core dies: no answer ever

    monkeypatch.setattr(host.time, "sleep", sleep)
    ok = host.request_window(wait=0.2)
    assert ok is False


def test_a_crash_in_one_step_keeps_the_owner_serving(monkeypatch):
    _publish()
    owner, started = _owner(monkeypatch)
    calls = []
    real = owner._step

    def step():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("psutil said no")
        real()

    owner._step = step
    monkeypatch.setattr(WindowOwner, "POLL", 0.02)
    owner.start()
    try:
        ok = host.request_window(wait=5)
        assert ok is True and len(calls) > 1
    finally:
        owner.stop()
