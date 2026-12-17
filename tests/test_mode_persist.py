"""The permission mode the user picks in the app survives a core restart (#1207).

Before: the pick lived only in the running chats. The core restarts by itself when an update is pulled (and on a tray
restart), and the new app state opened with [agent] permission_mode, "auto" by default: a chat set to full access was
back on auto a few minutes later, on the computer and on the phone, without the user choosing it."""
from __future__ import annotations

import tomllib

import httpx
import pytest

from alice import session as sess
from alice.app.server import APP_MODE_KEY, AppServer, AppState, start_mode
from alice.config import alice_home
from alice.config_scope import HOST, scope
from tests.conftest import FakeProvider, make_config


def _state(cfg, workdir):
    prov = FakeProvider("a", [])
    prov.script = lambda model, messages, tools, **kw: "tamam"
    return AppState(cfg, workdir, start_mode(cfg), provider_factory=lambda pc: prov)


@pytest.fixture
def cfg():
    return make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})


def _saved() -> dict:
    return tomllib.loads((alice_home() / "config.toml").read_text(encoding="utf-8-sig")).get("agent", {})


def test_full_access_survives_a_core_restart_on_the_computer_and_the_phone(cfg, workdir):
    state = _state(cfg, workdir)
    srv = AppServer(state).start()
    try:
        client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
        assert client.post("/api/mode", json={"mode": "yolo"}).json()["mode"] == "yolo"
    finally:
        srv.stop()
    assert _saved()[APP_MODE_KEY] == "yolo"
    # The core restarts: a new app state from the same config, as alice/app/host.py builds it.
    again = _state(cfg, workdir)
    assert again.agent.permissions.mode == "yolo"
    phone = again.chat_for(sess.new_session_id())  # the phone opens its own chat after the restart
    assert phone is not None and phone.agent.permissions.mode == "yolo"
    assert again.status()["mode"] == "yolo"


def test_a_pick_on_the_phone_is_kept_too(cfg, workdir):
    state = _state(cfg, workdir)
    phone = state.chat_for(sess.new_session_id())
    srv = AppServer(state).start()
    try:
        client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
        assert client.post("/api/mode", json={"mode": "yolo", "sid": phone.sid}).json()["ok"]
    finally:
        srv.stop()
    assert _state(cfg, workdir).agent.permissions.mode == "yolo"


def test_plan_is_not_kept_the_mode_under_it_is(cfg, workdir):
    """Plan mode is a step of one job: a restart in the middle of it comes back in the mode the user had before it."""
    state = _state(cfg, workdir)
    state.set_mode("yolo")
    state.set_mode("plan")
    assert state.agent.permissions.mode == "plan"
    assert _saved()[APP_MODE_KEY] == "yolo"
    assert _state(cfg, workdir).agent.permissions.mode == "yolo"


def test_lowering_the_mode_is_kept_as_well(cfg, workdir):
    state = _state(cfg, workdir)
    state.set_mode("yolo")
    state.set_mode("ask")
    assert _state(cfg, workdir).agent.permissions.mode == "ask"


def test_start_mode_falls_back_to_the_config_default():
    cfg = make_config({"brain": ["a:m"]})
    cfg.data.setdefault("agent", {}).pop(APP_MODE_KEY, None)
    cfg.data["agent"]["permission_mode"] = "ask"
    assert start_mode(cfg) == "ask"
    cfg.data["agent"][APP_MODE_KEY] = "plan"  # never written by the app; a hand edit does not start a new chat in plan
    assert start_mode(cfg) == "ask"
    cfg.data["agent"][APP_MODE_KEY] = "nonsense"
    assert start_mode(cfg) == "ask"
    cfg.data["agent"]["permission_mode"] = "nonsense"
    assert start_mode(cfg) == "auto"
    cfg.data["agent"][APP_MODE_KEY] = "yolo"
    assert start_mode(cfg) == "yolo"


def test_the_kept_mode_stays_on_this_computer():
    """A safety switch: full access picked on one computer must not reach another through the account's settings."""
    assert scope(f"agent.{APP_MODE_KEY}") == HOST


def test_a_failed_write_keeps_the_mode_for_this_run(cfg, workdir, monkeypatch):
    def boom(*a, **kw):
        raise OSError("read-only")

    monkeypatch.setattr("alice.config.set_config_value", boom)
    state = _state(cfg, workdir)
    state.set_mode("yolo")
    assert state.agent.permissions.mode == "yolo"


def test_settings_written_at_the_same_time_are_all_kept(monkeypatch):
    """The app serves the computer and the phone on threads: two settings saved at once must both land in config.toml.
    set_config_value read, changed and rewrote the whole file without a lock, so one write could drop the other."""
    import threading
    import time

    from alice import config

    real_read = config.Path.read_text

    def slow_read(self, *a, **kw):  # widen the gap between reading and writing the file, as a busy disk does
        text = real_read(self, *a, **kw)
        if self.name == "config.toml":
            time.sleep(0.02)
        return text

    monkeypatch.setattr(config.Path, "read_text", slow_read)
    keys = [f"race_key_{i}" for i in range(8)]
    threads = [threading.Thread(target=config.set_config_value, args=("agent", k, "x")) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    saved = _saved()
    assert [k for k in keys if saved.get(k) != "x"] == []


def test_two_picks_at_once_leave_the_chats_and_the_saved_mode_the_same(cfg, workdir):
    import threading

    state = _state(cfg, workdir)
    for _ in range(20):
        a = threading.Thread(target=state.set_mode, args=("yolo",))
        b = threading.Thread(target=state.set_mode, args=("ask",))
        a.start(), b.start()
        a.join(), b.join()
        assert _saved()[APP_MODE_KEY] == state.agent.permissions.mode
