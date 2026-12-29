"""Covers the paths of alice/app/host.py that test_app_host.py leaves out."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from alice.app import host
from alice.app import server as app_server
from alice.core import service

DEAD = 2**22 + 12345


def write_info(url: str, pid) -> None:
    host.info_path().parent.mkdir(parents=True, exist_ok=True)
    host.info_path().write_text(json.dumps({"url": url, "pid": pid}), encoding="utf-8")


@pytest.fixture(autouse=True)
def _clean():
    host._revived.clear()  # noqa: SLF001
    paths = (host.info_path(), host.restarting_path(), service.state_path())
    host.info_path().parent.mkdir(parents=True, exist_ok=True)  # the core creates ALICE's home before the app host
    yield
    host._revived.clear()  # noqa: SLF001
    for p in paths:  # os.remove: some tests patch Path.unlink and the path helpers
        try:
            os.remove(p)
        except OSError:
            pass  # never made, or gone already


# _alive and read_url


def test_alive_assumes_alive_when_psutil_fails(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)  # import psutil raises
    assert host._alive(DEAD) is True


def test_alive_is_false_without_a_pid():
    assert host._alive(None) is False and host._alive(0) is False


def test_read_url_rejects_non_dict_and_broken_json():
    host.info_path().parent.mkdir(parents=True, exist_ok=True)
    host.info_path().write_text("[1, 2]", encoding="utf-8")
    assert host.read_url() == ""
    host.info_path().write_text("{broken", encoding="utf-8")
    assert host.read_url() == ""


def test_read_url_without_url_is_empty():
    write_info(None, os.getpid())
    assert host.read_url() == ""


# restarting marker


def test_mark_restarting_ignores_write_errors(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(host, "restarting_path", lambda: blocker / "core-restarting")
    host.mark_restarting()  # parent is a file: OSError swallowed
    assert host.restarting() is False


def test_restarting_expires_after_the_grace_period():
    host.restarting_path().parent.mkdir(parents=True, exist_ok=True)
    host.restarting_path().write_text(str(time.time() - host.RESTART_GRACE - 1), encoding="utf-8")
    assert host.restarting() is False
    host.restarting_path().write_text("not a time", encoding="utf-8")
    assert host.restarting() is False


# revive_crashed


def _dead_state():
    service.state_path().parent.mkdir(parents=True, exist_ok=True)
    service.state_path().write_text(json.dumps({"pid": DEAD, "ts": 0}), encoding="utf-8")


def test_revive_ignores_a_non_dict_state():
    service.state_path().parent.mkdir(parents=True, exist_ok=True)
    service.state_path().write_text("[]", encoding="utf-8")
    assert host.revive_crashed(lambda: pytest.fail("should not start")) is False


def test_revive_still_starts_when_the_state_file_cannot_be_removed(monkeypatch):
    _dead_state()
    real = Path.unlink

    def unlink(self, *a, **k):
        if self == service.state_path():
            raise OSError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert host.revive_crashed(lambda: True) is True and host.restarting()


def test_revive_returns_false_when_start_raises():
    _dead_state()

    def start():
        raise RuntimeError("no python")

    assert host.revive_crashed(start) is False
    assert len(host._revived) == 1  # the attempt still counts toward the crash-loop limit  # noqa: SLF001


def test_revive_uses_service_start_detached_by_default(monkeypatch):
    _dead_state()
    monkeypatch.setattr(service, "start_detached", lambda: True)
    assert host.revive_crashed() is True


def test_revive_forgets_attempts_outside_the_window(monkeypatch):
    host._revived[:] = [time.time() - host.REVIVE_WINDOW - 1] * host.REVIVE_MAX  # noqa: SLF001
    _dead_state()
    assert host.revive_crashed(lambda: True) is True


# follow


def test_follow_revives_a_crashed_core_instead_of_closing(monkeypatch):
    monkeypatch.setattr(host, "revive_crashed", lambda: True)
    check = host.follow("http://x/?t=1")
    assert check() == ""


# attach


def test_attach_waits_less_for_a_running_core_without_address(monkeypatch):
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": os.getpid()})
    waits = []
    real_monotonic = time.monotonic
    start_at = real_monotonic()
    clock = iter([start_at, start_at + 0.1, start_at + 30.0])
    monkeypatch.setattr(host.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(host.time, "sleep", lambda s: waits.append(s))
    assert host.attach(start=lambda: pytest.fail("core already runs"), wait=600) == ""
    assert waits == [0.3]  # loop ended at the 20 s cap, not 600 s


def test_attach_returns_the_address_once_the_running_core_publishes_it(monkeypatch):
    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "pid": os.getpid()})
    calls = []

    def sleep(s):
        calls.append(s)
        if len(calls) == 2:
            write_info("http://late/?t=1", os.getpid())

    monkeypatch.setattr(host.time, "sleep", sleep)
    assert host.attach(start=lambda: pytest.fail("core already runs"), wait=5) == "http://late/?t=1"


def test_attach_starts_with_service_start_detached_by_default(monkeypatch):
    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    monkeypatch.setattr(service, "start_detached", lambda: False)
    assert host.attach(wait=5) == ""


# AppHost


class FakeServer:
    def __init__(self, state, fail_stop=False):
        self.state = state
        self.url = "http://127.0.0.1:9/?t=tok"
        self.stopped = 0
        self.fail_stop = fail_stop

    def start(self):
        return self

    def stop(self):
        self.stopped += 1
        if self.fail_stop:
            raise RuntimeError("stop failed")


class FakeState:
    def __init__(self, cfg, cwd, mode):
        self.cfg, self.cwd, self.mode = cfg, cwd, mode
        self.restart_hook = None
        self.watched = []
        self.agent = types.SimpleNamespace(busy=False)
        self._queued = []
        self.teams = {}
        self.chat = types.SimpleNamespace(working=False)
        self.run = False

    def watch_updates(self, x):
        self.watched.append(x)

    def running(self):
        return self.run


@pytest.fixture
def fakes(monkeypatch):
    made = {}

    def server(state):
        made["server"] = FakeServer(state)
        return made["server"]

    monkeypatch.setattr(app_server, "AppServer", server)
    monkeypatch.setattr(app_server, "AppState", FakeState)
    return made


def _cfg(mode=None):
    agent = {} if mode is None else {"permission_mode": mode}
    return types.SimpleNamespace(agent=agent)


def test_build_uses_default_workspace_and_permission_mode(fakes, monkeypatch, tmp_path):
    from alice import cli

    monkeypatch.setattr(cli, "default_workspace", lambda: tmp_path)
    restart = lambda: None  # noqa: E731
    h = host.AppHost(_cfg("ask"), restart=restart).start(background=False)
    assert h.cwd == tmp_path and h.state.cwd == tmp_path.resolve() and h.state.mode == "ask"
    assert h.state.restart_hook is restart and h.state.watched == [None]
    assert json.loads(host.info_path().read_text(encoding="utf-8")) == {"url": fakes["server"].url,
                                                                        "pid": os.getpid(), "window_owner": sys.platform == "win32"}
    h.stop()
    assert fakes["server"].stopped == 1 and not host.info_path().exists()


def test_build_defaults_to_auto_permission_mode(fakes, tmp_path):
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    assert h.state.mode == "auto"
    h.stop()


def test_build_records_the_error_and_keeps_going(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise ValueError("port in use" * 50)

    monkeypatch.setattr(app_server, "AppState", boom)
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    assert h.error.startswith("ValueError(") and len(h.error) == 300
    assert h.state is None and h.server is None and not host.info_path().exists()


def test_build_after_stop_stops_the_new_server(fakes, tmp_path):
    h = host.AppHost(_cfg(), cwd=tmp_path)
    h.stop()
    h.start(background=False)
    assert fakes["server"].stopped == 1 and h.server is None and not host.info_path().exists()


def test_start_in_background_runs_build_on_a_thread(fakes, tmp_path):
    h = host.AppHost(_cfg(), cwd=tmp_path).start()
    for t in threading.enumerate():
        if t.name == "alice-app-host":
            t.join(5)
    assert h.server is fakes["server"]
    h.stop()


def test_publish_without_server_writes_nothing():
    host.AppHost(_cfg()).publish()
    assert not host.info_path().exists()


def test_publish_clears_the_restarting_marker_and_ignores_write_errors(fakes, monkeypatch, tmp_path):
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    host.mark_restarting()
    h.publish()
    assert not host.restarting_path().exists()
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(host, "info_path", lambda: blocker / "app.json")
    h.publish()  # OSError swallowed
    h.stop()


def test_busy_reflects_every_kind_of_running_work(fakes, monkeypatch, tmp_path):
    from alice.tools import workflow

    assert host.AppHost(_cfg()).busy is False  # no state yet
    monkeypatch.setattr(workflow, "any_running", lambda: False)
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    st = h.state
    assert h.busy is False
    st.agent.busy = True
    assert h.busy is True
    st.agent.busy = False
    st._queued = ["next"]
    assert h.busy is True
    st._queued = []
    st.chat.working = True
    assert h.busy is True
    st.chat.working = False
    st.run = True
    assert h.busy is True
    st.run = False
    monkeypatch.setattr(workflow, "any_running", lambda: True)
    assert h.busy is True
    h.stop()


def test_stop_leaves_another_processes_app_json(fakes, tmp_path):
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    write_info("http://other/?t=1", os.getpid() + 1)
    h.stop()
    assert host.info_path().exists()


@pytest.mark.parametrize("content", ["{broken", "[1]"])
def test_stop_ignores_an_unreadable_or_odd_app_json(fakes, tmp_path, content):
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    host.info_path().write_text(content, encoding="utf-8")
    h.stop()
    assert fakes["server"].stopped == 1


def test_stop_swallows_server_stop_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "AppServer", lambda state: FakeServer(state, fail_stop=True))
    monkeypatch.setattr(app_server, "AppState", FakeState)
    h = host.AppHost(_cfg(), cwd=tmp_path).start(background=False)
    h.stop()  # does not raise
    assert not host.info_path().exists()


def test_stop_without_server_or_app_json():
    host.AppHost(_cfg()).stop()
