"""A process number that another program got after a crash, and an update that was cut short."""

from __future__ import annotations

import json
import time

import psutil
from pathlib import Path

import pytest

from alice import updater
from alice.app import host, system
from alice.core import service
from tests.test_self_update import at_clone, cfg, offline, push  # noqa: F401
from tests.test_updater import git, repos  # noqa: F401

OTHER = 2**22 + 777  # a number that stands for a process of another program


def reused_pid(monkeypatch, cmdline):
    class P:
        def __init__(self, pid):
            pass

        def cmdline(self):
            return cmdline

        def terminate(self):
            pytest.fail("ended another program")

        def wait(self, *a):
            pass

    monkeypatch.setattr(psutil, "pid_exists", lambda pid: True)
    monkeypatch.setattr(psutil, "Process", P)


def state_of(pid):
    service.state_path().parent.mkdir(parents=True, exist_ok=True)
    service.state_path().write_text(json.dumps({"pid": pid, "ts": time.time()}), encoding="utf-8")


def test_another_program_with_the_old_pid_is_not_the_core(monkeypatch):
    reused_pid(monkeypatch, ["editor.exe", "notes.txt"])
    state_of(OTHER)
    assert service.read_state()["running"] is False
    monkeypatch.setattr(service, "request_stop", lambda: pytest.fail("nothing to stop"))
    assert system.stop_core(wait=0, sleep=lambda s: None) is True


def test_a_real_core_still_counts(monkeypatch):
    reused_pid(monkeypatch, ["alice-core.exe", "-m", "alice", "core", "run"])
    state_of(OTHER)
    assert service.read_state()["running"] is True
    assert host._alive(OTHER) is True


def test_the_window_does_not_wait_for_another_program(monkeypatch):
    reused_pid(monkeypatch, ["editor.exe"])
    host.info_path().parent.mkdir(parents=True, exist_ok=True)
    host.info_path().write_text(json.dumps({"url": "http://old/", "pid": OTHER}), encoding="utf-8")
    assert host.read_url() == ""
    state_of(OTHER)
    started = []
    monkeypatch.setattr(host, "_revived", [])
    assert host.revive_crashed(lambda: started.append(1) or True) is True and started
    host.restarting_path().unlink(missing_ok=True)
    host.info_path().unlink()


@pytest.mark.parametrize("cmdline, open_", [
    (["C:\\Users\\x\\AppData\\Local\\alice\\python.exe", "-m", "alice", "voice"], False),
    (["C:\\Users\\x\\AppData\\Local\\alice\\alice-helper.exe", "-m", "alice", "hud"], False),
    (["C:\\Users\\x\\AppData\\Local\\alice\\python.exe", "-m", "alice", "app"], True),
    (["C:\\Python\\alice-app.exe", "-m", "alice"], True),
])
def test_appdata_in_a_path_is_not_an_open_app(monkeypatch, cmdline, open_):
    reused_pid(monkeypatch, cmdline)
    updater._app_pid_path().parent.mkdir(parents=True, exist_ok=True)
    updater._app_pid_path().write_text(str(OTHER), encoding="utf-8")
    assert updater.app_running() is open_
    updater._app_pid_path().unlink()


@pytest.mark.parametrize("step", ["_pip_needed", "smoke_test"])
def test_a_quit_in_the_middle_of_an_update_leaves_a_way_back(at_clone, offline, monkeypatch, step):  # noqa: F811
    clone, origin = at_clone
    old = git(clone, "rev-parse", "HEAD")
    new = push(origin, "new")

    def quit_(*a, **k):
        raise KeyboardInterrupt

    info = updater.check(cfg(channel="main"))
    monkeypatch.setattr(updater, step, quit_)
    with pytest.raises(KeyboardInterrupt):
        updater.apply_update(info, cfg(channel="main"))
    st = updater.read_state()
    assert (st.get("pending_health"), st.get("update_from"), st.get("update_to")) == (new, old, new)


def test_after_a_rollback_the_process_on_the_bad_version_restarts(at_clone, offline):  # noqa: F811
    clone, origin = at_clone
    good = git(clone, "rev-parse", "HEAD")
    bad = push(origin, "bad")
    ok, msg = updater.apply_update(updater.check(cfg(channel="main")), cfg(channel="main"))
    assert ok, msg
    updater.mark_running()  # this process runs the new version
    assert updater.rollback(clone, good, bad, "3 starts crashed")  # another process takes it back
    info = updater.check(cfg(channel="main"))
    assert info.stale and not info.hand_pulled


def test_a_check_that_never_started_is_a_failed_one():
    assert "startup_failure" in updater._FAILED


def test_a_start_during_the_update_does_not_count_against_it(monkeypatch):
    monkeypatch.setattr(updater, "local_commit", lambda repo: "new")
    updater.write_state(pending_health="new", update_from="old", bad_boots=0)
    with updater.update_lock():
        assert updater.boot_check(Path(".")) == "" and updater.read_state()["bad_boots"] == 0
    assert updater.boot_check(Path(".")) == "" and updater.read_state()["bad_boots"] == 1
