"""Once the app host is stopped it must not write app.json again. The background build released its lock before
publishing, so a core that shut down while the app server was still starting could write app.json after stop()
had removed it, and delete the core-restarting marker an update had just set: the open window then closed instead
of waiting for the new core."""

from __future__ import annotations

import json
import os
import sys
import types

from alice.app import host
from alice.app import server as app_server


class FakeServer:
    url = "http://127.0.0.1:9/?t=tok"

    def __init__(self, state):
        self.stopped = 0

    def start(self):
        return self

    def stop(self):
        self.stopped += 1


class FakeState:
    hook = None

    def __init__(self, cfg, cwd, mode):
        self.restart_hook = None

    def watch_updates(self, x):
        if FakeState.hook:
            FakeState.hook()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "AppServer", FakeServer)
    monkeypatch.setattr(app_server, "AppState", FakeState)
    monkeypatch.setattr(FakeState, "hook", None)
    host.info_path().parent.mkdir(parents=True, exist_ok=True)
    return host.AppHost(types.SimpleNamespace(agent={}), cwd=tmp_path)


def test_publish_after_stop_writes_nothing(monkeypatch, tmp_path):
    h = _setup(monkeypatch, tmp_path).start(background=False)
    assert host.info_path().exists()
    h.stop()
    assert not host.info_path().exists()
    host.mark_restarting()  # an update restart is under way
    h.publish()  # e.g. the phone bridge calls publish late
    assert not host.info_path().exists() and host.restarting()
    host.restarting_path().unlink()


def test_stop_during_the_build_leaves_no_app_json(monkeypatch, tmp_path):
    h = _setup(monkeypatch, tmp_path)

    def stop_now():  # shutdown arrives after the server is stored but before it is published
        host.mark_restarting()
        h.stop()

    monkeypatch.setattr(FakeState, "hook", stop_now)
    h.start(background=False)
    assert not host.info_path().exists() and host.restarting()
    host.restarting_path().unlink()


def test_publish_still_works_while_running(monkeypatch, tmp_path):
    h = _setup(monkeypatch, tmp_path).start(background=False)
    host.info_path().unlink()
    h.publish()
    assert json.loads(host.info_path().read_text(encoding="utf-8")) == {"url": FakeServer.url, "pid": os.getpid(), "window_owner": sys.platform == "win32"}
    h.stop()
