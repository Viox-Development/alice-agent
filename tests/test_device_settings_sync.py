"""The permission mode, model, effort and ultracode belong to the chat they are picked in, and both devices show the
chat's own (#1207, #1213).

Before (#1058), a pick reached the computer's front chat and the phone's chat both, the phone was told the front chat's
status whatever chat it had open, and a message from the phone copied the front chat's model and mode into the phone's
chat: two chats couldn't keep two models, and a chat set to full access dropped to whatever the computer's chat had."""
from __future__ import annotations

import queue
import time

import httpx
import pytest

from alice import session as sess
from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    prov.script = lambda model, messages, tools, **kw: "tamam"
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _phone_chat(state):
    """The phone's own chat: open in the background, not the one the computer shows."""
    chat = state.chat_for(sess.new_session_id())
    assert chat is not None and chat is not state.chat
    return chat


def _statuses(bus_q):
    out = []
    while True:
        try:
            ev = bus_q.get_nowait()
        except queue.Empty:
            return out
        if ev.get("type") == "status":
            out.append(ev)


def test_a_model_picked_on_the_phone_stays_in_the_phones_chat(app):
    state, client = app
    phone = _phone_chat(state)
    assert client.post("/api/model", json={"role": "brain", "ref": "a:other", "sid": phone.sid}).json()["ok"]
    assert phone.router.role_overrides["brain"] == ["a:other"]
    assert "brain" not in state.chat.router.role_overrides  # the computer's chat keeps its own
    assert "brain" not in state.router.role_overrides  # and new chats the default
    client.post("/api/model", json={"role": "brain", "ref": "reset", "sid": phone.sid})
    assert "brain" not in phone.router.role_overrides


def test_effort_and_ultracode_stay_in_their_chat(app):
    state, client = app
    phone = _phone_chat(state)
    st = client.post("/api/thinking", json={"level": "high", "sid": phone.sid}).json()
    assert st["ok"] and st["thinking"] == "high" and st["session"] == phone.sid
    assert phone.router.thinking_level("brain") == "high" and state.chat.router.thinking_level("brain") != "high"
    assert client.post("/api/ultracode", json={"on": True, "sid": phone.sid}).json()["ultracode"]
    assert phone.router.ultracode and not state.chat.router.ultracode
    # The old menu value "ultracode" on the effort list still turns the switch on.
    client.post("/api/ultracode", json={"on": False, "sid": phone.sid})
    client.post("/api/thinking", json={"level": "ultracode", "sid": phone.sid})
    assert phone.router.ultracode and not state.chat.router.ultracode


def test_a_request_without_sid_changes_only_the_front_chat(app):
    state, client = app
    phone = _phone_chat(state)
    client.post("/api/thinking", json={"level": "low"})
    assert state.chat.router.thinking_level("brain") == "low"
    assert phone.router.thinking_overrides.get("brain") != "low"


def test_the_permission_mode_stays_in_its_chat(app):
    state, client = app
    phone = _phone_chat(state)
    st = client.post("/api/mode", json={"mode": "yolo", "sid": phone.sid}).json()
    assert st["ok"] and st["mode"] == "yolo" and st["session"] == phone.sid
    assert phone.agent.permissions.mode == "yolo" and state.agent.permissions.mode == "auto"
    client.post("/api/mode", json={"mode": "plan"})  # from the computer, no sid
    assert state.agent.permissions.mode == "plan" and phone.agent.permissions.mode == "yolo"


@pytest.mark.parametrize("path, body", [
    ("/api/mode", {"mode": "ask"}),
    ("/api/thinking", {"level": "high"}),
    ("/api/ultracode", {"on": True}),
    ("/api/model", {"role": "brain", "ref": "a:other"}),
])
def test_every_change_tells_the_other_screen(app, path, body):
    state, client = app
    phone = _phone_chat(state)
    for sid, marked in (("", False), (phone.sid, True)):
        bus_q = state.bus.subscribe()
        seen: list[dict] = []
        want = sid or state.sid

        def about(want=want, seen=seen, bus_q=bus_q):
            seen.extend(_statuses(bus_q))
            return [e for e in seen if e["session"] == want]

        try:
            assert client.post(path, json={**body, "sid": sid}).json()["ok"]
            assert _wait(lambda: bool(about()), 5)
        finally:
            state.bus.unsubscribe(bus_q)
        last = about()[-1]
        # the front chat's status has no sid (the computer's window and the quick bar take it); another chat's has
        assert ("sid" in last) is marked
        if path == "/api/mode":
            assert last["mode"] == "ask"
        elif path == "/api/model":
            assert last["model"] == "a:other"
        elif path == "/api/thinking":
            assert last["thinking"] == "high"
        else:
            assert last["ultracode"]


def test_both_devices_see_the_same_chat_the_same(app):
    state, client = app
    phone = _phone_chat(state)
    client.post("/api/model", json={"role": "brain", "ref": "a:other", "sid": phone.sid})
    client.post("/api/mode", json={"mode": "yolo", "sid": phone.sid})
    st = client.get("/api/state", params={"sid": phone.sid}).json()
    assert (st["model"], st["mode"], st["session"]) == ("a:other", "yolo", phone.sid)
    front = client.get("/api/state").json()
    assert (front["model"], front["mode"], front["session"]) == ("a:m", "auto", state.sid)
    assert client.get("/api/models/all", params={"sid": phone.sid}).json()["pinned"] == "a:other"
    # the phone opens the chat that is in front on the computer: the same state
    assert client.get("/api/state", params={"sid": state.sid}).json()["mode"] == front["mode"]


def test_a_message_from_the_phone_keeps_its_chats_own_choices(app):
    """The root of the yolo -> auto drops: the phone's message copied the computer's front chat's mode and model."""
    state, client = app
    phone = _phone_chat(state)
    phone.router.role_overrides["brain"] = ["a:old"]
    phone.router.thinking_overrides["brain"] = "max"
    phone.agent.permissions.mode = "yolo"
    state.chat.router.role_overrides["brain"] = ["a:m"]
    state.chat.router.ultracode = True
    assert state.agent.permissions.mode == "auto"
    assert client.post("/api/send", json={"text": "selam", "sid": phone.sid}).json()["ok"]
    assert phone.router.role_overrides["brain"] == ["a:old"] and phone.router.thinking_overrides["brain"] == "max"
    assert phone.agent.permissions.mode == "yolo" and not phone.router.ultracode
    assert _wait(lambda: not phone.busy)


def test_a_new_chat_on_the_phone_starts_with_the_defaults(app):
    state, client = app
    state.chat.agent.permissions.mode = "yolo"
    state.chat.router.role_overrides["brain"] = ["a:front"]
    st = client.post("/api/new", json={"detached": True}).json()
    assert st["ok"] and st["session"] == st["sid"] != state.sid
    assert st["mode"] == "auto" and st["model"] == "a:m"


def test_a_pick_in_a_new_phone_chat_waits_for_its_first_message(app):
    """A chat with no message has no file to keep a pick in: it stays open, and isn't listed as an empty chat."""
    state, client = app
    sid = client.post("/api/new", json={"detached": True}).json()["sid"]
    client.post("/api/mode", json={"mode": "yolo", "sid": sid})
    assert not (sess.sessions_dir() / f"{sid}.json").exists()
    assert client.get("/api/state", params={"sid": sid}).json()["mode"] == "yolo"
    assert client.post("/api/send", json={"text": "selam", "sid": sid}).json()["ok"]
    assert _wait(lambda: sess.load_extra(sid).get("permission_mode") == "yolo")
