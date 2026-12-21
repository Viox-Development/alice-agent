"""Queued, delivered and read states for messages sent to a working chat or task (#1397). Each state is set only when
its event happened: queued in the app's hands, delivered into the conversation the model is sent, read once a model
answer that included it came back; a message the work never took in is "dropped", never "delivered"."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from alice.app.server import AppServer, AppState, display_history
from tests.conftest import FakeProvider, make_config, tool_call
from tests.test_agent import make_agent
from tests.test_side_pane import _run_pure, node


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


def test_a_steered_message_goes_queued_delivered_read_in_order(workdir):
    receipts: list[tuple[str, str]] = []
    seen_queued: list[list[tuple[str, str]]] = []
    calls = {"n": 0}

    def script(model, messages, tools, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            assert agent.steer("also read the README", mid="m1")
            seen_queued.append(agent.queued())
            assert receipts == []  # nothing is delivered while it only waits in the inbox
            return tool_call("list_dir", {"path": "."})
        if calls["n"] == 2:
            assert receipts == [("m1", "delivered")]  # in the conversation this call is sent, not yet read
            assert any("also read the README" in str(m.get("content")) for m in messages)
            return tool_call("list_dir", {"path": "."}, cid="c2")
        return "done"

    agent, _, _ = make_agent(script, workdir)
    agent.on_receipt = lambda mid, st: receipts.append((mid, st))
    assert agent.run_turn("look at the folder") == "done"
    assert seen_queued == [[("also read the README", "m1")]]
    assert receipts == [("m1", "delivered"), ("m1", "read")]  # read only after the answer that included it
    steer = next(m for m in agent.messages if m.get("_steer"))
    assert (steer["_mid"], steer["_receipt"]) == ("m1", "read")
    assert agent.queued() == []


def test_a_model_call_that_does_not_come_back_reads_nothing(workdir):
    agent, _, _ = make_agent(["ok"], workdir)
    got: list[tuple[str, str]] = []
    agent.on_receipt = lambda mid, st: got.append((mid, st))
    agent.messages.append({"role": "user", "content": "x", "_mid": "m9", "_receipt": "delivered"})
    agent._mark_read()  # nothing waits: no receipt
    assert got == [] and agent.messages[-1]["_receipt"] == "delivered"
    agent._unread = ["m9", "m9"]
    agent._mark_read()
    assert got == [("m9", "read")] and agent.messages[-1]["_receipt"] == "read"  # once, not twice


def test_messages_that_start_the_next_turn_are_delivered_then_read(workdir):
    agent, _, _ = make_agent(["first", "second"], workdir)
    got: list[tuple[str, str]] = []
    agent.on_receipt = lambda mid, st: got.append((mid, st))
    agent.next_turn_ids = ["m2", "", "m3"]
    agent.run_turn("two messages joined")
    user = next(m for m in agent.messages if m.get("role") == "user" and m.get("_mids"))
    assert user["_mids"] == ["m2", "m3"] and user["_receipt"] == "read"
    assert got == [("m2", "delivered"), ("m3", "delivered"), ("m2", "read"), ("m3", "read")]
    assert agent.next_turn_ids == []
    agent.run_turn("a plain message")  # an ordinary turn carries no receipt
    assert got[-1] == ("m3", "read") and "_mids" not in agent.messages[-2]


def test_take_inbox_hands_back_the_ids_too(workdir):
    agent, _, _ = make_agent(["ok"], workdir)
    agent.busy, agent._steering = True, True
    assert agent.steer("one", mid="a1") and agent.steer("two")  # a message without an id is still taken
    assert [t for t, _i in agent.take_inbox()] == ["one", "two"]
    assert agent.taken_ids == ["a1"] and agent.queued() == []


def test_history_shows_the_receipt_and_the_ids():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "job"},
            {"role": "user", "content": "[note]\nalso this", "_display": "also this", "_steer": True, "_mid": "m1",
             "_receipt": "read"},
            {"role": "user", "content": "a\n\nb", "_mids": ["m2", "m3"], "_receipt": "delivered"}]
    users = [it for it in display_history(msgs) if it["type"] == "user"]
    assert "receipt" not in users[0]
    assert (users[1]["rids"], users[1]["receipt"]) == (["m1"], "read")
    assert (users[2]["rids"], users[2]["receipt"]) == (["m2", "m3"], "delivered")


@pytest.fixture
def busy_app(workdir):
    """A chat whose first model call waits until the test lets it go, so messages can reach it while it works."""
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, quick_replies=False, suggestions=False)
    gate, entered = threading.Event(), threading.Event()
    calls = {"n": 0}

    def script(model, messages, tools, **kw):
        if any("Reply in one short" in str(m.get("content")) for m in messages[:1]):
            return "ok"
        calls["n"] += 1
        if calls["n"] == 1:
            entered.set()
            gate.wait(10)
            return tool_call("list_dir", {"path": "."})
        return "done"

    prov = FakeProvider("a", [])
    prov.script = script
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, gate, entered
    gate.set()
    srv.stop()


def _events(state):
    q = state.bus.subscribe()
    out: list[dict] = []

    def run():
        while True:
            ev = q.get()
            if ev is None:
                return
            out.append(ev)

    threading.Thread(target=run, daemon=True).start()
    return out


def _first(events, match):
    """The first event that matches, once the collector thread has taken it off the bus: the POST answers before the
    collector runs, and on a busy runner (Windows CI) the event was not in the list yet."""
    assert _wait(lambda: any(match(e) for e in list(events)))
    return next(e for e in list(events) if match(e))


def test_a_message_to_a_working_chat_shows_each_state(busy_app):
    state, client, gate, entered = busy_app
    events = _events(state)
    assert client.post("/api/send", json={"text": "look around"}).json()["ok"]
    assert entered.wait(5)
    r = client.post("/api/send", json={"text": "and the tests", "client_message_id": "phone-1"}).json()
    assert r["ok"]
    sent = _first(events, lambda e: e.get("type") == "user" and e.get("text") == "and the tests")
    assert (sent["rid"], sent["receipt"]) == ("phone-1", "queued")
    hist = client.get("/api/history").json()
    assert hist[-1] == {"type": "user", "text": "and the tests", "mi": None, "n_images": 0, "rids": ["phone-1"],
                        "receipt": "queued"}  # a page opened now still sees it
    # the phone's retry of the same send is not a second message
    assert client.post("/api/send", json={"text": "and the tests", "client_message_id": "phone-1"}).json()["duplicate"]
    gate.set()
    assert _wait(lambda: not state.chat.busy)
    assert _wait(lambda: [e["state"] for e in events if e.get("type") == "receipt"] == ["delivered", "read"])
    users = [it for it in client.get("/api/history").json() if it["type"] == "user"]
    assert [u.get("receipt") for u in users] == [None, "read"]


def test_a_message_the_work_never_took_in_is_not_delivered(busy_app):
    state, client, gate, entered = busy_app
    events = _events(state)
    assert client.post("/api/send", json={"text": "look around"}).json()["ok"]
    assert entered.wait(5)
    assert client.post("/api/send", json={"text": "wait, one more thing"}).json()["ok"]
    rid = _first(events, lambda e: e.get("type") == "user" and e.get("text") == "wait, one more thing")["rid"]
    state.stop()
    gate.set()
    assert _wait(lambda: not state.chat.busy)
    assert _wait(lambda: any(e.get("type") == "receipt" for e in events))
    assert [(e["mid"], e["state"]) for e in events if e.get("type") == "receipt"] == [(rid, "dropped")]


@node
def test_receipt_labels_never_go_back():
    out = _run_pure("""
      return {
        text: ["queued", "delivered", "read", "dropped", "x"].map(wvReceiptText),
        next: [wvReceiptNext("", "queued"), wvReceiptNext("queued", "delivered"), wvReceiptNext("read", "delivered"),
               wvReceiptNext("delivered", "read"), wvReceiptNext("queued", "dropped"), wvReceiptNext("read", "nope")],
      };
    """)
    assert out["text"] == ["Queued", "Delivered", "Read", "Not delivered: the work stopped first", ""]
    assert out["next"] == ["queued", "delivered", "read", "read", "dropped", "read"]
