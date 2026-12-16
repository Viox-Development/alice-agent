"""/clear empties the chat it is typed in, in place (hayat, Dec 16).

Before, /clear on the desktop and the phone opened a new empty chat and the one /clear was typed in kept every message;
in the terminal the saved chat kept its messages until the next turn (all of them if ALICE was closed right after).
Now the same chat (same id, same place in the list, same folder, mode and model) is emptied: its messages, the
model's context, the summarized archive, rewind checkpoints and usage. Every page showing it is told ("cleared").

The pages' side is in tests/test_slash_commands_pages.py.
"""
from __future__ import annotations

import io
import threading
from types import SimpleNamespace

import httpx
import pytest
from rich.console import Console

from alice import cli, kasa
from alice import session as sess
from alice.app.server import AppServer, AppState
from alice.permissions import Permissions
from alice.providers.router import Router
from alice.tools import ToolContext
from tests.conftest import FakeProvider, make_config
from tests.test_app import _hold_turn, _wait, collect


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, srv, client, prov
    srv.stop()


def _say(state, client, text="selam"):
    assert client.post("/api/send", json={"text": text}).json()["ok"]
    assert _wait(lambda: not state.chat.busy and any(m.get("role") == "assistant" for m in state.agent.messages))
    state.chat.save()
    return state.chat


def _user_texts(client, sid=""):
    hist = client.get("/api/history", params={"sid": sid} if sid else {}).json()
    return [h["text"] for h in hist if h["type"] == "user"]


def test_clear_empties_the_chat_in_front_and_keeps_it(app):
    state, srv, client, prov = app
    prov.script = lambda model, messages, tools, **kw: "cevap"
    chat = _say(state, client, "ilk")
    sid, n_sessions = state.sid, len(client.get("/api/sessions").json())
    state.set_mode("yolo")
    state.agent.stats["turns"] = 3
    sess.archive(sid, [{"role": "user", "content": "eski, özetlenmiş"}])
    sess.set_meta(sid, auto_title="Eski başlık", title="Benim adım")
    events, t = collect(state, lambda e: e["type"] == "cleared")

    r = client.post("/api/clear", json={}).json()

    t.join()
    assert r["ok"] and r["sid"] == sid and r["session"] == sid  # the same chat: no new one was opened
    assert state.chat is chat and state.sid == sid and len(client.get("/api/sessions").json()) <= n_sessions
    assert state.agent.messages[:1] and len(state.agent.messages) == 1  # only the system prompt is left
    assert _user_texts(client) == []
    assert not sess.archive_path(sid).exists()
    assert (sess.load(sid) or ("", None))[1] == []  # the saved chat is emptied too, not only the screen
    assert state.agent.permissions.mode == "yolo"  # the user's choices stay
    assert state.agent.stats["turns"] == 0
    meta = sess.load_meta().get(sid) or {}
    assert meta.get("title") == "Benim adım" and not meta.get("auto_title")  # the next request names it again
    assert {"type": "cleared", "sid": sid} in events

    prov.script = lambda model, messages, tools, **kw: "yeni cevap " + str(len(messages))
    _say(state, client, "sonra")
    assert _user_texts(client) == ["sonra"]
    sent = state.agent.messages
    assert not any(m.get("content") == "ilk" for m in sent)  # the model no longer sees the old conversation


def test_clear_the_phones_own_chat_leaves_the_computer_alone(app):
    state, srv, client, prov = app
    prov.script = lambda model, messages, tools, **kw: "cevap"
    _say(state, client, "masaüstü")
    desk = state.sid
    phone = client.post("/api/new", json={"detached": True}).json()["sid"]
    events, t = collect(state, lambda e: e["type"] == "busy" and e.get("value") is False and e.get("sid") == phone)
    assert client.post("/api/send", json={"text": "telefon", "sid": phone}).json()["ok"]
    t.join()
    assert _wait(lambda: state.find_chat(phone) is None)  # finished: saved and closed on the computer
    assert _user_texts(client, phone) == ["telefon"]

    r = client.post("/api/clear", json={"sid": phone}).json()

    assert r["ok"] and r["sid"] == phone and state.sid == desk
    assert _user_texts(client, phone) == [] and _user_texts(client) == ["masaüstü"]


def test_clear_a_saved_chat_that_is_not_open(app):
    state, srv, client, prov = app
    prov.script = lambda model, messages, tools, **kw: "cevap"
    _say(state, client, "kayıtlı")
    old = state.sid
    assert client.post("/api/new", json={}).json()["ok"] and state.sid != old
    assert state.find_chat(old) is None and (sess.load(old) or ("", None))[1]

    assert client.post("/api/clear", json={"sid": old}).json()["ok"]

    assert (sess.load(old) or ("", None))[1] == [] and state.find_chat(old) is None  # emptied on disk; not opened for it


def test_clear_a_new_chat_with_nothing_saved_is_fine(app):
    state, srv, client, prov = app
    phone = client.post("/api/new", json={"detached": True}).json()["sid"]
    assert client.post("/api/clear", json={"sid": phone}).json()["ok"]
    assert not (sess.sessions_dir() / f"{phone}.json").exists()  # nothing to empty: no file is made for it


def test_clear_waits_while_the_chat_is_working(app):
    state, srv, client, prov = app
    release = threading.Event()
    _hold_turn(state, release)
    prov.script = lambda model, messages, tools, **kw: "bitti"
    client.post("/api/send", json={"text": "uzun iş"})
    assert _wait(lambda: state.agent.busy)

    r = client.post("/api/clear", json={})

    assert r.status_code == 409 and r.json()["error"] == "stop the current job first"
    release.set()
    assert _wait(lambda: not state.agent.busy)
    assert any(m.get("content") == "bitti" for m in state.agent.messages)  # the job finished untouched


def test_clear_rejects_a_bad_id(app):
    state, srv, client, prov = app
    r = client.post("/api/clear", json={"sid": "../x"})
    assert r.status_code == 409 and not r.json()["ok"]


# ------------------------------------------------------------------------------------------------ the terminal
def test_terminal_clear_empties_the_saved_chat_too(workdir, monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    cfg = make_config({"brain": ["a:m1"], "fast": ["a:f"]})
    router = Router(cfg, auto_cache={})
    ctx = ToolContext(cwd=workdir, config=cfg)
    agent = SimpleNamespace(permissions=Permissions("auto"), tools={}, memory=None, config=cfg, messages=[])
    sid = sess.new_session_id()
    ctx.state[kasa.SESSION_KEY] = sid
    agent.messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "eski"}]
    sess.save(sid, agent.messages, ctx.cwd)
    sess.archive(sid, [{"role": "user", "content": "özetlenmiş"}])
    agent.reset = lambda: setattr(agent, "messages", agent.messages[:1])
    agent.checkpoints = {"a.py": "x"}

    assert cli.handle_slash("/clear", agent, router, ctx, cfg) is None  # pyright: ignore[reportArgumentType] - a stand-in agent

    assert agent.messages == [{"role": "system", "content": "sys"}] and agent.checkpoints == {}
    assert (sess.load(sid) or ("", None))[1] == [] and not sess.archive_path(sid).exists()
    assert "Conversation cleared" in buf.getvalue()
