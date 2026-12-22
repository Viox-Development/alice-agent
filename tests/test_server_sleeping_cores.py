"""Open sign-up without a core per idle account (#1271): cores of accounts with nothing to run sleep, a request
wakes them, and the server can cap the number of accounts."""

from __future__ import annotations

import json
import os
import sqlite3
import sys

import pytest

from alice import cloud
from alice.account import cloud_app, settings
from tests.test_account_api import Client, signup
from tests.test_server_remove import FakeProc, _api_at
from tests.test_account_api import fast_argon  # noqa: F401 (autouse fixture)


class Wall:
    t = 1_900_000_000.0

    def __call__(self):
        return self.t


def _sup(root, idle=600.0):
    procs = {}
    wall = Wall()
    sup = cloud.Supervisor(root, spawn=lambda a, r: procs.setdefault(a, []).append(FakeProc()) or procs[a][-1],
                           log=lambda s: None, idle=idle, wall=wall)
    return sup, procs, wall


def _touch_at(path, t):
    path.touch()
    os.utime(path, (t, t))


def test_an_account_with_nothing_to_run_sleeps_until_a_request(tmp_path):
    home = cloud.add_account("idle", tmp_path)
    sup, procs, wall = _sup(tmp_path)
    sup.sync()
    assert sup.running() == [] and "idle" not in procs  # a new, empty account costs no process
    cloud.wake(home)
    _touch_at(home / cloud.WAKE_NAME, wall.t)
    sup.sync()
    assert sup.running() == ["idle"]
    wall.t += 599
    sup.sync()
    assert sup.running() == ["idle"]
    wall.t += 2  # ten minutes without a request
    sup.sync()
    assert sup.running() == [] and procs["idle"][0].terminated
    sup.sync()
    assert len(procs["idle"]) == 1  # not started again until the next request
    _touch_at(home / cloud.WAKE_NAME, wall.t)
    sup.sync()
    assert len(procs["idle"]) == 2 and sup.running() == ["idle"]


@pytest.mark.parametrize("what", ["login", "key", "rules", "tasks", "prs", "feeds", "standing", "broken"])
def test_an_account_that_runs_something_by_itself_keeps_its_core(tmp_path, what):
    home = cloud.add_account("busy", tmp_path)
    if what == "login":
        (home / "cliproxy" / "auths").mkdir(parents=True)
        (home / "cliproxy" / "auths" / "codex-a@b.c.json").write_text(json.dumps({"type": "codex", "refresh_token": "r"}))
    elif what == "key":
        (home / ".env").write_text("# keys\nOPENAI_API_KEY=sk-1\n")
    elif what == "rules":
        (home / "rules.json").write_text(json.dumps([{"name": "r"}]))
    elif what == "tasks":
        (home / "tasks.json").write_text(json.dumps([{"name": "daily"}]))
    elif what == "prs":
        (home / "prwatch.json").write_text(json.dumps([{"repo": "a/b", "number": 1}]))
    elif what == "feeds":
        (home / "feeds.toml").write_text('[[feed]]\nname = "x"\n')
    elif what == "standing":
        with sqlite3.connect(home / "standing-tasks.db") as db:
            db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, data TEXT)")
            db.execute("INSERT INTO tasks VALUES ('t', '{}')")
        db.close()
    else:  # a file that doesn't read: the core is kept, never put to sleep on a guess
        (home / "rules.json").write_text("{not json")
    assert cloud.runs_by_itself(home)
    sup, procs, wall = _sup(tmp_path)
    sup.sync()
    wall.t += 10_000
    sup.sync()
    assert sup.running() == ["busy"] and len(procs["busy"]) == 1


def test_empty_files_dont_keep_a_core(tmp_path):
    home = cloud.add_account("empty", tmp_path)
    (home / ".env").write_text("# nothing yet\n\n")
    (home / "rules.json").write_text("[]")
    (home / "tasks.json").write_text("[]")
    (home / "feeds.toml").write_text("")
    (home / "cliproxy" / "auths").mkdir(parents=True)
    with sqlite3.connect(home / "standing-tasks.db") as db:
        db.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, data TEXT)")
    db.close()
    assert not cloud.runs_by_itself(home)


def test_idle_minutes_come_from_the_server_config(tmp_path):
    assert cloud.idle_seconds(tmp_path) == cloud.IDLE
    (tmp_path / "config.toml").write_text("[server]\ncore_idle_minutes = 0\n")
    assert cloud.idle_seconds(tmp_path) == 0  # 0: every core keeps running, as before
    sup, procs, _ = _sup(tmp_path, idle=None)
    cloud.add_account("idle", tmp_path)
    sup.sync()
    assert sup.running() == ["idle"]
    (tmp_path / "config.toml").write_text("[server]\ncore_idle_minutes = 5\n")
    assert cloud.idle_seconds(tmp_path) == 300
    (tmp_path / "config.toml").write_text("[server\n")
    assert cloud.idle_seconds(tmp_path) == cloud.IDLE


@pytest.mark.skipif(sys.platform != "linux", reason="a short Unix socket path")
def test_a_request_waits_for_a_sleeping_core(tmp_path, monkeypatch):
    import socket
    import threading

    home = cloud.add_account("idle", tmp_path)
    monkeypatch.setattr(cloud_app, "WAKE_WAIT", 5.0)
    path = home / cloud_app.SOCKET_NAME

    def core_starts():
        import time

        while not (home / cloud.WAKE_NAME).exists():
            time.sleep(0.05)
        time.sleep(0.3)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(1)
        conn, _ = srv.accept()
        conn.close()
        srv.close()

    t = threading.Thread(target=core_starts, daemon=True)
    t.start()
    sock, key = cloud_app._connect_waking(home)
    sock.close()
    t.join(5)
    assert key == "" and (home / cloud.WAKE_NAME).exists()
    monkeypatch.setattr(cloud_app, "WAKE_WAIT", 0.0)
    path.unlink()
    with pytest.raises(OSError):
        cloud_app._connect_waking(home)


def test_the_server_can_cap_the_number_of_accounts(tmp_path, monkeypatch):
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    assert settings.load(tmp_path).max_accounts == settings.DEFAULT_ACCOUNTS  # never without a limit by itself
    (tmp_path / "config.toml").write_text("[server]\nmax_accounts = 1\n")
    assert settings.load(tmp_path).max_accounts == 1
    server = _api_at(tmp_path)
    server.api.max_accounts = 1
    signup(server, Client(server), name="first")
    late = Client(server)
    late.address = "9.9.9.9"
    status, body = late.call("POST", "/v1/signup", {"name": "second", **late.device_fields()}, auth=False)
    assert status == 403 and body["code"] == "full"
    (tmp_path / "config.toml").write_text("[server]\nmax_accounts = 'x'\n")
    assert settings.load(tmp_path).max_accounts == settings.DEFAULT_ACCOUNTS
    (tmp_path / "config.toml").write_text("[server\n")
    assert not settings.load(tmp_path).signup  # a config that doesn't read takes nobody new
    server.store.close()
