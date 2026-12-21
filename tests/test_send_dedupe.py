"""/api/send de-dupes the phone's client_message_id like the cloud backend does (#1273).

The phone's outbox (alice/app/static/backend.js) sends a message again with the same client_message_id when the answer
got lost (a relay timeout, the app killed mid-send). The PC used to ignore the id, so the retry ran the same prompt a
second time: a second turn, with its commands and messages done twice."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config

MID = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, prov
    srv.stop()


@pytest.fixture
def sends(app, monkeypatch):
    """state.send replaced by a recorder: these tests are about which sends reach it, not about the turn."""
    state, client, _ = app
    calls: list[tuple] = []
    answers: list[tuple[bool, str | None]] = []

    def send(text, images=None, sid="", **kw):
        calls.append((text, images, sid, kw))
        return answers.pop(0) if answers else (True, None)

    monkeypatch.setattr(state, "send", send)
    return state, client, calls, answers


def _wait_idle(state, prov, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if prov.calls and not state.chat.busy:
            return
        time.sleep(0.05)
    raise AssertionError("the turn did not end")


def test_a_retried_send_runs_the_turn_once(app):
    state, client, prov = app
    prov.script.extend(["tamam", "tamam"])
    body = {"text": "dosyayı sil", "sid": "", "client_message_id": MID, "images": [], "files": []}
    r = client.post("/api/send", json=body)
    assert r.status_code == 200 and r.json() == {"ok": True, "error": None, "client_message_id": MID,
                                                  "duplicate": False}
    _wait_idle(state, prov)
    r = client.post("/api/send", json=body, headers={"X-Alice-Client": "phone"})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["duplicate"] is True
    _wait_idle(state, prov)
    asked = [m for m in state.chat.agent.messages if m.get("role") == "user" and "dosyayı sil" in str(m.get("content"))]
    assert len(asked) == 1
    assert len([c for c in prov.calls if c["tools"]]) == 1  # one turn (a call with no tools is the chat's title)


def test_the_same_id_with_another_message_is_refused(sends):
    _, client, calls, _ = sends
    assert client.post("/api/send", json={"text": "bir", "client_message_id": MID}).json()["ok"]
    r = client.post("/api/send", json={"text": "iki", "client_message_id": MID})
    assert r.status_code == 409 and r.json()["code"] == "id_reused" and r.json()["ok"] is False
    # Another chat or other attachments are another message too.
    assert client.post("/api/send", json={"text": "bir", "sid": "baska-sohbet", "client_message_id": MID}).status_code \
        == 409
    assert client.post("/api/send", json={"text": "bir", "images": ["AAAA"], "client_message_id": MID}).status_code \
        == 409
    assert [c[0] for c in calls] == ["bir"]


def test_a_refused_send_can_be_tried_again_with_the_same_id(sends):
    _, client, calls, answers = sends
    answers.append((False, "ALICE is running right now"))
    r = client.post("/api/send", json={"text": "bekle", "client_message_id": MID})
    assert r.status_code == 409 and r.json() == {"ok": False, "error": "ALICE is running right now"}
    r = client.post("/api/send", json={"text": "bekle", "client_message_id": MID})
    assert r.status_code == 200 and r.json()["duplicate"] is False
    assert len(calls) == 2


def test_sends_without_an_id_are_never_de_duped(sends):
    _, client, calls, _ = sends
    for _i in range(2):
        assert client.post("/api/send", json={"text": "aynı"}).json() == {"ok": True, "error": None}
    assert client.post("/api/send", json={"text": "aynı", "client_message_id": ""}).json()["ok"]
    assert len(calls) == 3


def test_a_bad_id_is_refused(sends):
    _, client, calls, _ = sends
    for bad in (123, ["x"], "x" * 65):
        r = client.post("/api/send", json={"text": "selam", "client_message_id": bad})
        assert r.status_code == 400, bad
    assert calls == []


def test_the_id_table_is_bounded(sends, monkeypatch):
    state, client, calls, _ = sends
    monkeypatch.setattr(state, "SENT_IDS_MAX", 2)
    for mid in ("a1", "a2", "a3"):
        assert client.post("/api/send", json={"text": "m", "client_message_id": mid}).json()["duplicate"] is False
    assert list(state._sent_ids) == ["a2", "a3"]
    assert client.post("/api/send", json={"text": "m", "client_message_id": "a3"}).json()["duplicate"] is True
    # The oldest one was forgotten: it runs again rather than the table growing for ever.
    assert client.post("/api/send", json={"text": "m", "client_message_id": "a1"}).json()["duplicate"] is False
    assert len(calls) == 4


def test_a_retry_during_the_first_send_waits_for_it(app, monkeypatch):
    state, client, _ = app
    calls: list[str] = []
    entered = threading.Event()

    def slow_send(text, images=None, sid="", **kw):
        calls.append(text)
        entered.set()
        time.sleep(0.4)
        return True, None

    monkeypatch.setattr(state, "send", slow_send)
    out: list[dict] = []
    t = threading.Thread(target=lambda: out.append(
        client.post("/api/send", json={"text": "yavaş", "client_message_id": MID}).json()))
    t.start()
    assert entered.wait(5)
    second = client.post("/api/send", json={"text": "yavaş", "client_message_id": MID}).json()
    t.join()
    assert calls == ["yavaş"]
    assert out[0]["duplicate"] is False and second["duplicate"] is True


def test_the_phone_client_and_files_still_reach_send(sends):
    _, client, calls, _ = sends
    files = [{"name": "notlar.txt", "text": "satır"}]
    r = client.post("/api/send", json={"text": "özetle", "files": files, "client_message_id": MID},
                    headers={"X-Alice-Client": "phone"})
    assert r.json()["ok"]
    # the message's id goes along too: it is the id of its receipt when the chat is working (#1397)
    assert calls == [("özetle", [], "", {"files": files, "client": "phone", "mid": MID})]
