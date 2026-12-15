"""The permission mode, model, effort and ultracode follow the user across the computer and the phone (#1058).

Before: the endpoints changed only the computer's front chat and answered only the caller. A pick on the phone landed on
the PC's chat while the phone's own chat kept answering with the old one, a chat open in the background kept the mode it
was opened with, and the other screen kept its old pills."""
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


def test_a_model_picked_on_the_phone_reaches_both_chats(app):
    state, client = app
    phone = _phone_chat(state)
    assert client.post("/api/model", json={"role": "brain", "ref": "a:other", "sid": phone.sid}).json()["ok"]
    assert phone.router.role_overrides["brain"] == ["a:other"]
    assert state.chat.router.role_overrides["brain"] == ["a:other"]
    assert state.router.role_overrides["brain"] == ["a:other"]  # still the default for new chats
    client.post("/api/model", json={"role": "brain", "ref": "reset", "sid": phone.sid})
    assert "brain" not in phone.router.role_overrides and "brain" not in state.chat.router.role_overrides


def test_effort_and_ultracode_from_either_device_reach_both_chats(app):
    state, client = app
    phone = _phone_chat(state)
    st = client.post("/api/thinking", json={"level": "high", "sid": phone.sid}).json()
    assert st["ok"] and st["thinking"] == "high"
    assert phone.router.thinking_level("brain") == "high" and state.chat.router.thinking_level("brain") == "high"
    assert client.post("/api/ultracode", json={"on": True, "sid": phone.sid}).json()["ultracode"]
    assert phone.router.ultracode and state.chat.router.ultracode
    # The old menu value "ultracode" on the effort list still turns the switch on for both.
    client.post("/api/ultracode", json={"on": False, "sid": phone.sid})
    client.post("/api/thinking", json={"level": "ultracode", "sid": phone.sid})
    assert phone.router.ultracode and state.chat.router.ultracode


def test_a_request_without_sid_changes_only_the_front_chat(app):
    state, client = app
    phone = _phone_chat(state)
    client.post("/api/thinking", json={"level": "low"})
    assert state.chat.router.thinking_level("brain") == "low"
    assert phone.router.thinking_overrides.get("brain") != "low"


def test_the_permission_mode_reaches_every_live_chat(app):
    state, client = app
    phone = _phone_chat(state)
    st = client.post("/api/mode", json={"mode": "yolo", "sid": phone.sid}).json()
    assert st["ok"] and st["mode"] == "yolo"
    assert phone.agent.permissions.mode == "yolo" and state.agent.permissions.mode == "yolo"
    client.post("/api/mode", json={"mode": "plan"})  # from the computer, no sid
    assert phone.agent.permissions.mode == "plan"


@pytest.mark.parametrize("path, body", [
    ("/api/mode", {"mode": "ask"}),
    ("/api/thinking", {"level": "high"}),
    ("/api/ultracode", {"on": True}),
    ("/api/model", {"role": "brain", "ref": "a:other"}),
])
def test_every_change_tells_the_other_screen(app, path, body):
    state, client = app
    bus_q = state.bus.subscribe()
    seen: list[dict] = []
    try:
        assert client.post(path, json=body).json()["ok"]
        assert _wait(lambda: bool(seen.extend(_statuses(bus_q)) or seen), 5)
    finally:
        state.bus.unsubscribe(bus_q)
    last = seen[-1]
    if path == "/api/mode":
        assert last["mode"] == "ask"
    elif path == "/api/model":
        assert last["model"] == "a:other"
    elif path == "/api/thinking":
        assert last["thinking"] == "high"
    else:
        assert last["ultracode"]


def test_a_message_from_the_phone_uses_the_choices_its_pills_show(app):
    state, client = app
    phone = _phone_chat(state)
    phone.router.role_overrides["brain"] = ["a:old"]
    phone.router.thinking_overrides["brain"] = "max"
    state.chat.router.role_overrides["brain"] = ["a:m"]
    state.chat.router.thinking_overrides.pop("brain", None)
    state.chat.router.ultracode = True
    assert client.post("/api/send", json={"text": "selam", "sid": phone.sid}).json()["ok"]
    assert phone.router.role_overrides["brain"] == ["a:m"]
    assert "brain" not in phone.router.thinking_overrides and phone.router.ultracode
    assert _wait(lambda: not phone.busy)


def test_a_task_alice_started_keeps_its_own_choices(app):
    state, client = app
    task = _phone_chat(state)
    task.ctx.state["report_to"] = state.sid
    task.router.role_overrides["brain"] = ["a:task"]
    state.chat.router.role_overrides["brain"] = ["a:m"]
    assert client.post("/api/send", json={"text": "devam", "sid": task.sid}).json()["ok"]
    assert task.router.role_overrides["brain"] == ["a:task"]
    assert _wait(lambda: not task.busy)
