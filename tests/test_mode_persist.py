"""Each chat keeps its own permission mode across core restarts, app updates and the other device (#1207).

Before: the mode lived only in the running chats. The core restarts by itself when an update is pulled (and on a tray
restart), and the new app state opened every chat with [agent] permission_mode, "auto" by default: on 2026-12-17 the
chat was in full access at 11:17, the core restarted at 11:19, and the phone's next message at 11:23 ran in auto. A
message from the phone also copied the computer's front chat's mode into the phone's chat. Now the mode is saved in the
chat's session file and new chats start with Settings' default permission mode."""
from __future__ import annotations

import time
import tomllib

import httpx
import pytest

from alice import session as sess
from alice.app.server import APP_MODE_KEY, DEFAULT_MODE_KEY, AppServer, AppState, start_mode
from alice.config import alice_home
from alice.config_scope import HOST, scope
from tests.conftest import FakeProvider, make_config


_STATES: list = []


def _state(cfg, workdir, served=False):
    """served: an AppServer is started on it, and its stop() closes the state."""
    prov = FakeProvider("a", [])
    prov.script = lambda model, messages, tools, **kw: "tamam"
    state = AppState(cfg, workdir, start_mode(cfg), provider_factory=lambda pc: prov)
    return state if served else _keep(state)


def _keep(state):
    _STATES.append(state)
    return state


@pytest.fixture(autouse=True)
def _shut_down_states():
    """A state left running saves its chats after the test, into the next test's home: close each one."""
    yield
    while _STATES:
        _STATES.pop().shutdown()


@pytest.fixture
def cfg():
    return make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _say(state, client, text="selam", sid=""):
    """One finished turn, so the chat is saved and can be reopened."""
    assert client.post("/api/send", json={"text": text, "sid": sid}).json()["ok"]
    chat = state.find_chat(sid) if sid else state.chat
    assert _wait(lambda: chat is None or not chat.busy)
    assert _wait(lambda: (sess.sessions_dir() / f"{sid or state.sid}.json").exists())


def _client(state, srv):
    return httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)


def _saved() -> dict:
    path = alice_home() / "config.toml"
    if not path.exists():
        return {}
    return tomllib.loads(path.read_text(encoding="utf-8-sig")).get("agent", {})


def test_full_access_survives_a_core_restart_and_the_phone(cfg, workdir):
    """Done when (#1207): set yolo, restart the core, reopen from the phone: still yolo."""
    state = _state(cfg, workdir, served=True)
    srv = AppServer(state).start()
    try:
        client = _client(state, srv)
        _say(state, client)
        sid = state.sid
        assert client.post("/api/mode", json={"mode": "yolo"}).json()["mode"] == "yolo"
    finally:
        srv.stop()
    assert sess.load_extra(sid)["permission_mode"] == "yolo"
    assert DEFAULT_MODE_KEY not in _saved() and APP_MODE_KEY not in _saved()  # a pick is the chat's, not a default
    # The core restarts: a new app state from the same config, as alice/app/host.py builds it.
    again = _state(cfg, workdir, served=True)
    srv = AppServer(again).start()
    try:
        client = _client(again, srv)
        st = client.get("/api/state", params={"sid": sid}).json()  # the phone opens the chat
        assert st["mode"] == "yolo" and st["session"] == sid
        _say(again, client, "telefondan", sid=sid)  # and writes to it: it runs in yolo
        assert sess.load_extra(sid)["permission_mode"] == "yolo"
        assert again.resume(sid) and again.agent.permissions.mode == "yolo"  # on the computer too
    finally:
        srv.stop()


def test_yolo_set_on_the_computer_is_shown_and_used_on_the_phone(cfg, workdir):
    """Done when (#1207): set yolo on desktop, open the same chat on the phone: yolo shown and used."""
    used: list[str] = []
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, start_mode(cfg), provider_factory=lambda pc: prov)

    def answer(model, messages, tools, **kw):
        live = state.find_chat(watch[0]) if watch else None
        if live is not None:
            used.append(live.agent.permissions.mode)  # the mode the turn runs in
        return "tamam"

    watch: list[str] = []
    prov.script = answer
    srv = AppServer(state).start()
    try:
        client = _client(state, srv)
        _say(state, client)
        sid = state.sid
        client.post("/api/mode", json={"mode": "yolo"})
        client.post("/api/new", json={})  # the computer moves on to another chat, in the default mode
        assert state.sid != sid and state.agent.permissions.mode == "auto"
        assert client.get("/api/state", params={"sid": sid}).json()["mode"] == "yolo"  # the phone's pill
        watch.append(sid)
        _say(state, client, "telefondan", sid=sid)
        assert used and set(used) == {"yolo"}
        assert state.agent.permissions.mode == "auto"  # the computer's chat didn't get it
    finally:
        srv.stop()


def test_two_chats_keep_two_modes(cfg, workdir):
    state = _state(cfg, workdir, served=True)
    srv = AppServer(state).start()
    try:
        client = _client(state, srv)
        _say(state, client)
        a = state.sid
        client.post("/api/mode", json={"mode": "yolo"})
        client.post("/api/new", json={})
        _say(state, client)
        b = state.sid
        client.post("/api/mode", json={"mode": "ask"})
        assert client.post("/api/resume", json={"id": a}).json()["mode"] == "yolo"
        assert client.post("/api/resume", json={"id": b}).json()["mode"] == "ask"
    finally:
        srv.stop()


def test_new_chats_start_with_the_default_from_settings(cfg, workdir):
    state = _state(cfg, workdir, served=True)
    srv = AppServer(state).start()
    try:
        client = _client(state, srv)
        r = client.post("/api/assistant/set", json={"section": "agent", "key": DEFAULT_MODE_KEY, "value": "yolo"}).json()
        assert r["ok"] and _saved()[DEFAULT_MODE_KEY] == "yolo"
        assert state.status()["default_mode"] == "yolo"
        assert client.post("/api/new", json={}).json()["mode"] == "yolo"
        assert client.post("/api/new", json={"detached": True}).json()["mode"] == "yolo"  # the phone's new chat
        bad = client.post("/api/assistant/set", json={"section": "agent", "key": DEFAULT_MODE_KEY, "value": "plan"})
        assert not bad.json()["ok"]  # plan is one job's step, never a default
    finally:
        srv.stop()
    assert _state(cfg, workdir).agent.permissions.mode == "yolo"  # and after a restart


def test_plan_is_not_kept_the_mode_under_it_is(cfg, workdir):
    """Plan mode is a step of one job: a restart in the middle of it comes back in the mode the chat had before it."""
    state = _state(cfg, workdir)
    state.set_mode("yolo")
    state.set_mode("plan")
    assert state.agent.permissions.mode == "plan"
    state.chat.agent.messages.append({"role": "user", "content": "x"})
    state.chat.save()
    assert sess.load_extra(state.sid)["permission_mode"] == "yolo"


def test_lowering_the_mode_is_kept_as_well(cfg, workdir):
    state = _state(cfg, workdir)
    state.chat.agent.messages.append({"role": "user", "content": "x"})
    state.set_mode("yolo")
    state.set_mode("ask")
    assert sess.load_extra(state.sid)["permission_mode"] == "ask"


def test_a_chat_saved_before_modes_were_kept_opens_in_the_default(cfg, workdir):
    sess.save("20261201-101010", [{}, {"role": "user", "content": "eski"}], workdir, {"started": 1.0})
    cfg.data["agent"][DEFAULT_MODE_KEY] = "ask"
    state = _state(cfg, workdir)
    assert state.resume("20261201-101010") and state.agent.permissions.mode == "ask"


def test_start_mode_reads_the_default_then_the_older_settings():
    cfg = make_config({"brain": ["a:m"]})
    agent = cfg.data.setdefault("agent", {})
    agent.pop(APP_MODE_KEY, None)
    agent.pop(DEFAULT_MODE_KEY, None)
    agent["permission_mode"] = "ask"
    assert start_mode(cfg) == "ask"
    agent[APP_MODE_KEY] = "plan"  # never a default; a hand edit does not start a new chat in plan
    assert start_mode(cfg) == "ask"
    agent[APP_MODE_KEY] = "nonsense"
    assert start_mode(cfg) == "ask"
    agent["permission_mode"] = "nonsense"
    assert start_mode(cfg) == "auto"
    agent[APP_MODE_KEY] = "yolo"  # #1209's last pick still counts while no default is set
    assert start_mode(cfg) == "yolo"
    agent[DEFAULT_MODE_KEY] = "ask"
    assert start_mode(cfg) == "ask"


def test_the_default_mode_stays_on_this_computer():
    """A safety switch: full access set on one computer must not reach another through the account's settings."""
    assert scope(f"agent.{DEFAULT_MODE_KEY}") == HOST
    assert scope(f"agent.{APP_MODE_KEY}") == HOST


def test_a_task_follows_its_chats_mode_up_and_down(cfg, workdir):
    """Tasks started while the chat was in auto kept auto after it went to yolo (#1207): now they follow it."""
    import threading

    from alice import subagents

    hold = threading.Event()
    prov = FakeProvider("a", [])
    prov.script = lambda model, messages, tools, **kw: (hold.wait(10), "tamam")[1]
    state = _keep(AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov))
    try:
        api = state.chat.ctx.state["sessions"]
        sid, err = api.start("bir iş", "İş", False, subagents.Options())
        assert not err
        task = state.find_chat(sid)
        assert task is not None and task.agent.permissions.mode == "auto"
        state.set_mode("yolo")
        assert task.agent.permissions.mode == "yolo"
        state.set_mode("ask")
        assert task.agent.permissions.mode == "ask"
    finally:
        hold.set()
    _wait(lambda: state.find_chat(sid) is None and not state.chat.busy)


def test_a_task_of_a_closed_chat_follows_its_saved_mode(cfg, workdir):
    state = _state(cfg, workdir)
    parent = "20261201-090000"
    sess.save(parent, [{}, {"role": "user", "content": "x"}], workdir, {"permission_mode": "yolo"})
    sess.set_meta("20261201-090001", title="iş", task={"parent": parent})
    sess.save("20261201-090001", [{}, {"role": "user", "content": "iş"}], workdir, {})
    task = state.chat_for("20261201-090001")
    assert task is not None and task.agent.permissions.mode == "yolo"  # not the computer's front chat's auto
    assert state.agent.permissions.mode == "auto"


def test_settings_written_at_the_same_time_are_all_kept(monkeypatch):
    """The app serves the computer and the phone on threads: two settings saved at once must both land in config.toml.
    set_config_value read, changed and rewrote the whole file without a lock, so one write could drop the other."""
    import threading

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
