"""The signed phone chat API: a phone -> the account server (real HTTP) -> the account core's private listener -> a
real Agent with a synthetic provider. No running ALICE, no accounts, no keys or network needed.

  python -m pytest -q -p no:cacheprovider tests/test_cloud_app.py
"""
from __future__ import annotations

import http.client
import base64
import dataclasses
import json
import os
import queue
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import cloud, hosts
from alice.account import api, cloud_app, cloud_chat, crypto, device, passwords, serve
from alice.config import Config, alice_home
from alice.providers.openai_compat import ChatResult, ProviderError
from alice.providers.router import ChatRouter


@pytest.fixture(autouse=True)
def no_wait_for_a_sleeping_core(monkeypatch):
    """A core that isn't there answers 503 at once here; waiting for a sleeping one (#1271) is tested on its own."""
    monkeypatch.setattr(cloud_app, "WAKE_WAIT", 0.0)

BASE = "/v1/app/api/v1/"


class Phone:
    """A device: its own keys and tokens, signing every request like alice.account.client does."""

    def __init__(self, server):
        self.server = server
        self.keys = crypto.DeviceKeys.generate()
        self.token = ""
        self.account = ""

    def signup(self, name, secret=None):
        signup = secret is None
        secret = secret or passwords.new_totp_secret()
        step = int(time.time() // passwords.TOTP_STEP) + (0 if signup else 1)  # a code is good once: the next one
        data = {"name": name, "password": "correct horse battery staple", "totp_code": passwords.totp_at(secret, step),
                "kind": "phone", "device_name": "Test", "device": self.keys.public.to_dict()}
        if signup:
            data["totp_secret"] = crypto.b64(secret)
        result = self.call("/v1/signup" if signup else "/v1/signin", data)
        self.token, self.account = result["tokens"]["access"], result["account"]
        return secret

    def open(self, rest, data=None, *, signed=True, headers=None, token=True):
        path = rest if rest.startswith("/") else BASE + rest
        method, body = ("GET", b"") if data is None else ("POST", json.dumps(data).encode())
        h = api.sign_request(self.keys, method, path, body) if signed else {}
        if self.token and token:
            h["Authorization"] = "Bearer " + self.token
        h.update(headers or {})
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=10)
        conn.request(method, path, body, h)
        return conn, conn.getresponse(), path

    def call(self, rest, data=None, expected=200, **kw):
        conn, r, path = self.open(rest, data, **kw)
        try:
            body = r.read()
            assert r.status == expected, (rest, r.status, body)
            if path.startswith(BASE):
                assert r.getheader("X-Alice-Api-Version") == "1" and r.getheader("Cache-Control") == "no-store"
            return json.loads(body)
        finally:
            conn.close()

    def events(self, rest="events"):
        conn, r, _ = self.open(rest)
        assert r.status == 200, r.read()
        assert r.getheader("Content-Type").startswith("text/event-stream") and r.getheader("X-Accel-Buffering") == "no"
        return Stream(conn, r)


class Stream:
    def __init__(self, conn, response):
        self.conn, self.r = conn, response

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.conn.close()

    def next(self):
        """The next event; ": ping" keepalives are skipped."""
        while True:
            line = self.r.readline()
            assert line, "the stream ended"
            if line.startswith(b"data: "):
                assert self.r.readline() == b"\n"
                return json.loads(line[6:])
            assert line == b": ping\n" and self.r.readline() == b"\n", line

    def until(self, kind, limit=60):
        seen = []
        for _ in range(limit):
            ev = self.next()
            seen.append(ev)
            if ev["type"] == kind:
                return seen
        raise AssertionError(f"no {kind} in {[e['type'] for e in seen]}")


class Synthetic:
    """A provider that answers by script: text, or a callable(model, messages, on_delta, cancel)."""

    def __init__(self, state):
        self.state = state

    def chat_stream(self, model, messages, on_delta, cancel=None, **kw):
        assert not kw.get("tools") or all(t["function"]["name"] in cloud_chat.TOOLS_WITHOUT_WORKSPACE
                                          for t in kw["tools"])
        self.state.prompts.append(messages)
        last = messages[-1]["content"].split("\n\n[")[0]  # the app adds a time line to the message
        if last in self.state.script:
            return self.state.script[last](model, messages, on_delta, cancel)
        on_delta("Hello ")
        on_delta("world!")
        return ChatResult({"role": "assistant", "content": "Hello world!"}, "test", model)

    chat = chat_stream


@pytest.fixture
def app(tmp_path, monkeypatch):
    root = alice_home()
    assert tmp_path in root.parents or root.is_relative_to(Path(os.environ["ALICE_HOME"]))
    monkeypatch.delenv("ALICE_KEY_FILE", raising=False)
    monkeypatch.setattr(passwords, "MEMORY_KIB", 64)
    monkeypatch.setattr(passwords, "ITERATIONS", 1)
    monkeypatch.setattr(passwords, "LANES", 1)
    monkeypatch.setattr(cloud_chat, "KEEPALIVE", 0.2)
    # The Unix socket is tested on its own (test_listen_makes_the_unix_socket...): a test's folder is too deep for its
    # 108-character path limit. Everything else runs over the loopback listener, the same protocol.
    monkeypatch.setattr(cloud_app, "UNIX", False)
    monkeypatch.setattr(cloud_app, "LIVE_CHECK", 0.0)
    keys = {}
    device.forget_cache()
    account_api = serve.build(root, SimpleNamespace(name="fake", save=keys.__setitem__, load=keys.__getitem__))
    account_api.settings = dataclasses.replace(account_api.settings, password_signup=True)
    server = api.make_server(account_api, port=0)
    http_thread = threading.Thread(target=server.serve_forever, daemon=True)
    http_thread.start()
    cfg = Config({"providers": {"test": {"base_url": "https://1.1.1.1/v1"}}, "roles": {"brain": ["test:fake"]},
                  "agent": {"auto_models": False, "max_steps": 4}})
    state = SimpleNamespace(prompts=[], script={}, cores={}, listeners=[], cfg=cfg, root=root, server=server)

    def start(phone, config=None):
        """The account's core: its chats and its private listener, as alice.account.cloud_chat.listen makes them."""
        stop(phone)
        home = cloud.add_account(phone.account, root)
        chats = cloud_chat.Chats(phone.account, home, config or cfg, provider_factory=lambda pc: Synthetic(state))
        listener = cloud_chat._bind(home, chats)
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        state.cores[phone.account] = (chats, listener, home)
        return chats

    def stop(phone):
        core = state.cores.pop(phone.account, None)
        if core:
            core[1].shutdown()
            core[1].server_close()
            core[0].close()
            for name in (cloud_app.SOCKET_NAME, cloud_app.PORT_NAME):
                (core[2] / name).unlink(missing_ok=True)

    state.start, state.stop = start, stop
    try:
        yield state
    finally:
        for account in list(state.cores):
            chats, listener, home = state.cores.pop(account)
            listener.shutdown()
            listener.server_close()
            chats.close()
        server.shutdown()
        http_thread.join()
        server.server_close()
        account_api.store.close()
        device.forget_cache()


def turn(phone, sid, text, stream, mid=None):
    mid = mid or str(uuid.uuid4())
    assert phone.call("send", {"sid": sid, "text": text, "client_message_id": mid})["ok"]
    return mid, stream.until("turn_done")


# ---------------------------------------------------------------------------------------------------- the happy path
def test_chat_end_to_end(app):
    phone = Phone(app.server)
    phone.signup("synthetic")
    app.start(phone)
    hello = phone.call("hello")
    assert hello["host"] == "cloud" and hello["api_version"] == 1 and hello["min_app_version"]
    assert phone.call("sessions") == []
    made = phone.call("new", {"detached": True})
    sid = made["sid"]
    assert made["ok"] and made["session"] == sid and made["host"] == "cloud" and made["busy"] is False
    assert phone.call("state?sid=" + sid)["session"] == sid
    assert phone.call("history?brief=1&sid=" + sid) == []
    assert phone.call("sessions") == []  # an empty chat isn't listed until it has a message

    with phone.events("events?sid=" + sid) as stream:
        first = stream.next()
        assert first["type"] == "status" and first["session"] == sid
        mid, seen = turn(phone, sid, "Merhaba", stream)
    kinds = [e["type"] for e in seen]
    assert kinds[:2] == ["user", "busy"] and seen[0]["text"] == "Merhaba" and seen[0]["client_message_id"] == mid
    assert kinds.index("stream_start") < kinds.index("delta") < kinds.index("stream_end") < kinds.index("turn_done")
    assert "".join(e["text"] for e in seen if e["type"] == "delta") == "Hello world!"
    assert next(e for e in seen if e["type"] == "stream_end")["text"] == "Hello world!"
    assert all(e["sid"] == sid for e in seen) and seen[-1]["outcome"] == "done"

    # the history has the PC's shape: {type: user|assistant, text}
    time.sleep(0.2)
    history = phone.call("history?brief=1&sid=" + sid)
    assert [(i["type"], i["text"]) for i in history] == [("user", "Merhaba"), ("assistant", "Hello world!")]
    rows = phone.call("sessions")
    assert [(r["id"], r["title"], r["host"]) for r in rows] == [(sid, "Merhaba", "cloud")] and rows[0]["updated"] > 0
    opened = phone.call("resume", {"id": sid, "detached": True})
    assert opened["ok"] and opened["sid"] == sid and opened["history"] == history and opened["session"] == sid
    # the chat is a saved ALICE chat of host "cloud" in the account's home, not something of the server's
    saved = json.loads((alice_home() / "sessions" / f"{sid}.json").read_text(encoding="utf-8"))
    assert saved["account"] == phone.account and [m["role"] for m in saved["messages"]] == ["user", "assistant"]


def test_a_second_message_sees_the_first(app):
    phone = Phone(app.server)
    phone.signup("conversation")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    with phone.events() as stream:
        stream.next()
        turn(phone, sid, "one", stream)
        turn(phone, sid, "two", stream)
    roles = [(m["role"], m["content"].split("\n\n[")[0]) for m in app.prompts[-1][1:]]  # the app adds a time line
    assert roles == [("user", "one"), ("assistant", "Hello world!"), ("user", "two")]
    assert "no tools" not in str(app.prompts[-1][0])  # a real chat with the app's own system prompt


def test_the_stream_streams(app):
    """A reply's words reach the phone while the model is still writing, not when the turn ends."""
    phone = Phone(app.server)
    phone.signup("streaming")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    release = threading.Event()

    def slow(model, messages, on_delta, cancel):
        on_delta("first ")
        assert release.wait(10)
        on_delta("second")
        return ChatResult({"role": "assistant", "content": "first second"}, "test", model)

    app.script["slow"] = slow
    with phone.events("events?sid=" + sid) as stream:
        stream.next()
        phone.call("send", {"sid": sid, "text": "slow", "client_message_id": str(uuid.uuid4())})
        seen = stream.until("delta")
        assert seen[-1]["text"] == "first " and not release.is_set()
        assert phone.call("state?sid=" + sid)["busy"] is True
        release.set()
        seen = stream.until("turn_done")
        assert [e["text"] for e in seen if e["type"] == "delta"] == ["second"]
        assert phone.call("state?sid=" + sid)["busy"] is False


def test_send_is_idempotent(app):
    phone = Phone(app.server)
    phone.signup("idempotent")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    mid = str(uuid.uuid4())
    msg = {"sid": sid, "text": "once", "client_message_id": mid}
    with phone.events() as stream:
        stream.next()
        with ThreadPoolExecutor(6) as pool:  # a flaky phone retrying at once
            results = list(pool.map(lambda _: phone.call("send", msg), range(6)))
        assert sum(not r["duplicate"] for r in results) == 1 and all(r["ok"] for r in results)
        stream.until("turn_done")
    assert phone.call("send", msg)["duplicate"]
    phone.call("send", {**msg, "text": "changed"}, 409)  # an id is for one message
    phone.call("send", {**msg, "sid": phone.call("new", {})["sid"]}, 409)
    app.start(phone)  # the core restarts: the ledger is on disk, nothing runs again
    assert phone.call("send", msg)["duplicate"]
    time.sleep(0.3)
    assert len(app.prompts) == 1
    assert [i["text"] for i in phone.call("history?sid=" + sid)] == ["once", "Hello world!"]


def test_messages_run_in_order_and_survive_a_restart(app):
    phone = Phone(app.server)
    phone.signup("ordered")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    gate = threading.Event()
    app.script["a"] = lambda model, m, on_delta, cancel: (gate.wait(10), ChatResult(
        {"role": "assistant", "content": "A"}, "test", model))[1]
    ids = [str(uuid.uuid4()) for _ in range(2)]
    phone.call("send", {"sid": sid, "text": "a", "client_message_id": ids[0]})
    deadline = time.time() + 10
    while not app.prompts and time.time() < deadline:
        time.sleep(0.02)
    phone.call("send", {"sid": sid, "text": "b", "client_message_id": ids[1]})
    queued = phone.call("history?sid=" + sid)
    assert [i["text"] for i in queued if i["type"] == "user"] == ["a", "b"]  # both show, b as waiting
    assert phone.call("state")["running"] == [sid]
    gate.set()
    deadline = time.time() + 10
    while len(app.prompts) < 2 and time.time() < deadline:
        time.sleep(0.05)
    assert [p[-1]["content"].split("\n\n[")[0] for p in app.prompts] == ["a", "b"]


def test_a_turn_cut_off_by_a_restart_is_not_run_twice(app):
    phone = Phone(app.server)
    phone.signup("restarted")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    mid = str(uuid.uuid4())
    started, hold = threading.Event(), threading.Event()

    def hang(model, messages, on_delta, cancel):
        started.set()
        while not cancel() and not hold.wait(0.05):
            pass
        raise ProviderError("unreachable", "gone")

    app.script["hang"] = hang
    phone.call("send", {"sid": sid, "text": "hang", "client_message_id": mid})
    assert started.wait(10)
    app.stop(phone)  # the core goes away mid-turn
    app.start(phone)
    assert phone.call("send", {"sid": sid, "text": "hang", "client_message_id": mid})["duplicate"]
    history = phone.call("history?sid=" + sid)
    assert any(i["type"] == "info" and cloud_chat.INTERRUPTED in i["text"] for i in history)
    assert len(app.prompts) == 1


def test_stop(app):
    phone = Phone(app.server)
    phone.signup("stopper")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    started = threading.Event()

    def forever(model, messages, on_delta, cancel):
        on_delta("thinking...")
        started.set()
        while not cancel():
            time.sleep(0.02)
        raise ProviderError("unreachable", "cancelled")

    app.script["forever"] = forever
    with phone.events() as stream:
        stream.next()
        phone.call("send", {"sid": sid, "text": "forever", "client_message_id": str(uuid.uuid4())})
        assert started.wait(10)
        phone.call("send", {"sid": sid, "text": "after", "client_message_id": str(uuid.uuid4())})
        assert phone.call("stop", {"sid": sid}) == {"ok": True}
        seen = stream.until("turn_done")
        assert seen[-1]["outcome"] == "stopped"
        time.sleep(0.3)
    assert phone.call("state?sid=" + sid)["busy"] is False
    assert len(app.prompts) == 1  # the waiting message was dropped, not run
    phone.call("stop", {})  # nothing running is fine


def test_deleting_a_cloud_chat_removes_it_and_releases_its_folder(app, monkeypatch, tmp_path):
    """#1277: the phone deletes a cloud chat (long press); its turns, file and title go, and its workspace folder is
    released so the next cleanup removes it instead of keeping it for workspace_keep."""
    ws = _Ws(tmp_path / "ws")
    monkeypatch.setattr(cloud_chat, "workspace", lambda: ws)
    phone = Phone(app.server)
    phone.signup("deleter")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    phone.call("send", {"sid": sid, "text": "hello", "client_message_id": str(uuid.uuid4())})
    deadline = time.time() + 10
    while not any(s["id"] == sid for s in phone.call("sessions")) and time.time() < deadline:
        time.sleep(0.05)
    assert any(s["id"] == sid for s in phone.call("sessions"))
    assert phone.call("session/delete", {"id": sid}) == {"ok": True}
    assert not any(s["id"] == sid for s in phone.call("sessions"))
    phone.call("history?sid=" + sid, expected=404)
    assert [c for _a, c in ws.released] == [sid]  # the folder goes with the next gc
    assert phone.call("session/delete", {"id": sid}) == {"ok": True}  # deleting twice is fine
    phone.call("session/delete", {}, 400)
    phone.call("session/delete", {"id": "../x"}, 400)


def test_the_delete_command_is_in_the_vocabulary():
    assert cloud_app.command("POST", cloud_app.PREFIX + "session/delete", b'{"id": "20261219-210000-ab12"}') == \
        {"op": "session/delete", "sid": "20261219-210000-ab12"}
    with pytest.raises(cloud_app.BadRequest):
        cloud_app.command("POST", cloud_app.PREFIX + "session/delete", b'{"sid": "20261219-210000-ab12"}')
    assert cloud_app.command("GET", cloud_app.PREFIX + "session/delete", b"") is None


# ------------------------------------------------------------------------------------------------ models that fail
def test_without_a_model_the_chat_says_so(app):
    phone = Phone(app.server)
    phone.signup("nomodel")
    app.start(phone, Config({"providers": {}, "roles": {"brain": ["auto"]}, "agent": {"auto_models": False}}))
    sid = phone.call("new", {})["sid"]
    assert phone.call("state?sid=" + sid)["model_ready"] is False
    with phone.events() as stream:
        stream.next()
        _mid, seen = turn(phone, sid, "merhaba", stream)
    errors = [e for e in seen if e["type"] == "error"]
    assert [e["code"] for e in errors] == ["no_model"] and "No AI model" in errors[0]["text"]
    assert seen[-1]["outcome"] == "no_model"
    assert any(e["type"] == "stream_end" and "No AI model" in e["text"] for e in seen)
    history = phone.call("history?sid=" + sid)
    assert [i["type"] for i in history] == ["user", "assistant"] and "No AI model" in history[1]["text"]
    assert not app.prompts  # no provider was called


def test_a_provider_that_fails_ends_the_turn(app):
    phone = Phone(app.server)
    phone.signup("failing")
    app.start(phone)
    sid = phone.call("new", {})["sid"]

    def refuse(model, messages, on_delta, cancel):
        raise ProviderError("auth", "PROVIDER_SAYS_NO", status=401)

    def explode(model, messages, on_delta, cancel):
        raise RuntimeError("PRIVATE_DIAGNOSTIC /srv/secret")

    app.script["refuse"], app.script["explode"] = refuse, explode
    with phone.events() as stream:
        stream.next()
        _mid, seen = turn(phone, sid, "refuse", stream)
        assert seen[-1]["outcome"] == "model_failed"
        assert [e["code"] for e in seen if e["type"] == "error"] == ["model_failed"]
    app.start(phone)  # a refused key puts the provider out for a while; a fresh core tries again
    with phone.events() as stream:
        stream.next()
        _mid, seen = turn(phone, sid, "explode", stream)
        assert seen[-1]["outcome"] == "error"
        assert "PRIVATE_DIAGNOSTIC" not in json.dumps(seen) and any(e["type"] == "error" for e in seen)
        _mid, seen = turn(phone, sid, "fine", stream)  # the chat is still usable
        assert seen[-1]["outcome"] == "done"
    assert "PRIVATE_DIAGNOSTIC" not in json.dumps(phone.call("history?sid=" + sid))


# ----------------------------------------------------------------------------------------------- who may do what
def test_auth_and_the_vocabulary(app):
    phone = Phone(app.server)
    phone.call("hello", expected=401)  # no account at all
    secret = phone.signup("demo")
    phone.call("hello", expected=503)  # signed in, but its core isn't running
    phone.call("events", expected=503)
    phone.call("hello", expected=401, signed=False)  # a token without the device's signature
    phone.call("hello", expected=401, token=False)  # a signature without a token
    app.start(phone)
    assert phone.call("hello")["host"] == "cloud"

    pending = Phone(app.server)  # the same account on a device nobody approved
    pending.signup("demo", secret)
    pending.call("hello", expected=403)
    pending.call("events", expected=403)

    proof = api.sign_request(phone.keys, "GET", BASE + "state", b"")
    phone.call("state", headers=proof)
    phone.call("state", headers=proof, expected=401)  # a replayed request
    other = api.sign_request(phone.keys, "GET", BASE + "state", b"")
    phone.call("state?sid=", headers=other, expected=401)  # a signature for another target

    for path in ("config", "remote/screen", "hello/x", "../state", "%2e%2e/config", "sessions/", "api/v1/state", ""):
        phone.call(path, expected=404)
    phone.call("new", expected=404)  # GET on a POST op
    phone.call("state", {}, 404)  # POST on a GET op
    for path in ("state?sid=../", "state?sid=1", "state?sid=" + "a" * 64, "history?sid=&sid=", "events?t=foo",
                 "sessions?account=local", "history?brief=2", "state?sid=20261217-170000&x=1", "state?%"):
        phone.call(path, expected=400)
    sid = phone.call("new", {})["sid"]
    assert phone.call("new", {})["sid"] == sid  # an empty chat is reused, not piled up
    for body in ({"cwd": "root"}, {"detached": "yes"}, {"account": "local"}):
        phone.call("new", body, 400)
    msg = {"sid": sid, "text": "test", "client_message_id": str(uuid.uuid4())}
    for change in ({"client_message_id": "bad"}, {"client_message_id": None}, {"client_message_id": "x" * 36},
                   {"sid": ""}, {"sid": "../x"}, {"account": "local"}, {"host": "pc"}, {"model": "gpt"},
                   {"text": ""}, {"text": "   "}, {"text": 7}, {"images": ["abc"]}, {"files": [{"name": "a"}]},
                   {"text": "x" * 32769}, {"text": "bad \ud800 text"}):
        phone.call("send", {**msg, **change}, 400)
    phone.call("send", {**{k: v for k, v in msg.items() if k != "client_message_id"}}, 400)
    phone.call("resume", {"detached": True}, 400)
    phone.call("resume", {"id": "20261217-170000-zzzz"}, 404)
    phone.call("send", {**msg, "sid": "20261217-170000-zzzz"}, 404)
    phone.call("history?sid=20261217-170000-zzzz", expected=404)
    phone.call("events?sid=20261217-170000-zzzz", expected=404)
    conn, r, _ = phone.open(BASE + "new", {"x": "y" * 70_000})  # over the body limit
    assert r.status == 413
    conn.close()
    assert cloud_app.MAX_SEND_BODY < api.MAX_BODY  # the account API lets a send with pictures through
    conn, r, _ = phone.open(BASE + "send", {"x": "y" * (cloud_app.MAX_SEND_BODY + 1)})  # a send has room for pictures
    assert r.status == 413
    conn.close()
    assert not app.prompts


def test_an_account_reaches_only_its_own_core(app):
    a, b = Phone(app.server), Phone(app.server)
    for phone, name in ((a, "alpha"), (b, "beta")):
        phone.signup(name)
        app.start(phone)
    sid = a.call("new", {})["sid"]
    msg = {"text": "mine", "sid": sid, "client_message_id": str(uuid.uuid4())}
    with a.events() as stream:
        stream.next()
        a.call("send", msg)
        stream.until("turn_done")
    assert [r["id"] for r in a.call("sessions")] == [sid] and b.call("sessions") == []
    for op in (f"history?sid={sid}", f"state?sid={sid}", f"events?sid={sid}"):
        b.call(op, expected=404)
    b.call("send", msg, 404)
    b.call("resume", {"id": sid}, 404)
    b.call("stop", {"sid": sid}, 404)  # nothing of A's stops
    assert not b.call("send", {**msg, "sid": b.call("new", {})["sid"]})["duplicate"]  # B's ids are B's own
    # the core itself refuses another account's command, whatever socket it came in on
    core = app.cores[a.account][0]
    assert core.request({"op": "sessions", "account": b.account, "sid": ""})[0] == 403
    assert core.request({"op": "history", "account": "local", "sid": ""})[0] == 403
    # the account server never builds a path from anything but the account it authenticated
    assert cloud_app.account_home(app.root, a.account) == app.root / "accounts" / a.account
    with pytest.raises(ValueError):
        cloud_app.account_home(app.root, hosts.LOCAL_ACCOUNT)
    with pytest.raises(ValueError):
        cloud_app.account_home(app.root, "../escape")


def test_core_down_is_a_clear_503(app):
    phone = Phone(app.server)
    phone.signup("lonely")
    for op, data in (("hello", None), ("sessions", None), ("state", None), ("events", None),
                     ("new", {}), ("send", {"sid": "20261217-170000-abcd", "text": "x",
                                            "client_message_id": str(uuid.uuid4())})):
        body = phone.call(op, data, 503)
        assert body["ok"] is False and body["code"] == "core_down" and "cloud ALICE" in body["error"]
    app.start(phone)
    phone.call("hello")
    app.stop(phone)
    body = phone.call("sessions", expected=503)  # it went away again
    assert body["code"] == "core_down"
    assert cloud_app.dispatch(None, "x", "GET", BASE + "hello", b"", lambda: True).status == 503


def test_a_stream_ends_when_the_device_signs_out(app):
    phone = Phone(app.server)
    phone.signup("leaving")
    app.start(phone)
    watcher = Phone(app.server)
    watcher.keys, watcher.token, watcher.account = phone.keys, phone.token, phone.account
    with phone.events() as stream:
        stream.next()
        phone.call("/v1/signout", {})
        deadline = time.time() + 10
        while time.time() < deadline:
            if not stream.r.readline():
                break
        else:
            raise AssertionError("the stream outlived the sign-out")
    watcher.call("events", expected=401)


# --------------------------------------------------------------------------------- the listener and the wire format
def test_commands(tmp_path):
    ok = cloud_app.command
    assert ok("GET", BASE + "hello", b"") == {"op": "hello", "sid": ""}
    assert ok("GET", BASE + "history?brief=1&sid=20261217-170000-k3f9", b"") == {
        "op": "history", "sid": "20261217-170000-k3f9", "brief": True}
    assert ok("GET", BASE + "state?sid=", b"")["sid"] == ""
    assert ok("POST", BASE + "new", b"") == {"op": "new", "sid": ""}
    assert ok("POST", BASE + "resume", b'{"id":"20261217-170000"}')["sid"] == "20261217-170000"
    mid = str(uuid.uuid4())
    sent = ok("POST", BASE + "send", json.dumps({"sid": "20261217-170000-2", "text": "hi", "client_message_id": mid.upper(),
                                                 "images": [], "files": []}).encode())
    assert sent == {"op": "send", "sid": "20261217-170000-2", "text": "hi", "client_message_id": mid, "images": [], "files": []}
    for method, path in (("GET", "/v1/vaults"), ("GET", "/v1/app/api/state"), ("GET", BASE + "remote/screen"),
                         ("DELETE", BASE + "state"), ("PUT", BASE + "new"), ("POST", BASE + "events")):
        assert ok(method, path, b"") is None
    for method, path, body in (("GET", BASE + "state?sid=x", b""), ("GET", BASE + "hello", b"{}"),
                               ("POST", BASE + "new?x=1", b"{}"), ("POST", BASE + "new", b"[]"),
                               ("POST", BASE + "new", b"{"), ("POST", BASE + "new", b"{" * 5000)):
        with pytest.raises(cloud_app.BadRequest):
            ok(method, path, body)


def test_the_listener_is_private(app, tmp_path):
    phone = Phone(app.server)
    phone.signup("private")
    app.start(phone)
    home = app.cores[phone.account][2]
    if cloud_app.UNIX:
        assert (home / cloud_app.SOCKET_NAME).stat().st_mode & 0o777 == 0o600
    else:  # no Unix sockets on Windows: a loopback port that answers only a command that carries its key
        info = json.loads((home / cloud_app.PORT_NAME).read_text(encoding="utf-8"))
        assert len(info["key"]) >= 32
        if os.name == "posix":
            assert (home / cloud_app.PORT_NAME).stat().st_mode & 0o777 == 0o600
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=5) as s:
            s.sendall(json.dumps({"op": "sessions", "account": phone.account, "sid": ""}).encode() + b"\n")
            assert s.makefile("rb").readline() == b""  # no key: closed, nothing said
    # a command that doesn't fit one line, or isn't JSON, gets nothing
    sock, key = cloud_app.connect(home)
    with sock:
        sock.sendall(b"not json\n")
        assert sock.makefile("rb").readline() == b""


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or os.name != "posix", reason="Linux deployment")
def test_listen_makes_the_unix_socket_in_the_account_home(tmp_path, monkeypatch):
    import tempfile

    with tempfile.TemporaryDirectory(dir="/tmp") as folder:  # a Unix socket's path is short
        root = Path(folder).resolve()
        home = cloud.add_account("alpha", root)
        for k, v in hosts.account_env("alpha", root).items():
            monkeypatch.setenv(k, v)
        monkeypatch.setenv("ALICE_SERVER_ROOT", str(root))
        cfg = Config({"providers": {}, "roles": {"brain": ["auto"]}, "agent": {"auto_models": False}})
        with cloud_chat.listen("alpha", cfg) as chats:
            assert chats is not None
            assert (home / "chat.sock").stat().st_mode & 0o777 == 0o600
            result = cloud_app.dispatch(root, "alpha", "POST", BASE + "new", b"{}", lambda: True)
            assert result.status == 200 and result.body["ok"] and result.body["sid"]
            assert cloud_app.dispatch(root, "beta", "GET", BASE + "hello", b"", lambda: True).status == 503
        assert not (home / "chat.sock").exists()


def test_listen_refuses_a_core_that_is_not_the_accounts_own(tmp_path, monkeypatch, capsys):
    root = tmp_path / "server"
    cloud.add_account("alpha", root)
    cfg = Config({"providers": {}})
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    with cloud_chat.listen("alpha", cfg) as chats:  # a PC's ALICE, or a core started by hand
        assert chats is None
    monkeypatch.setenv("ALICE_SERVER_ROOT", str(root))
    with cloud_chat.listen("alpha", cfg) as chats:  # the server's root is not the account's home
        assert chats is None
    assert "not serving chats" in capsys.readouterr().err


def test_cloud_chats_get_only_tools_that_need_no_pc(app):
    from alice.tools.placement import ANYWHERE_TOOLS

    cfg = cloud_chat.cloud_config(Config({"providers": {"test": {"base_url": "https://1.1.1.1/v1"},
                                                         "ollama": {"base_url": "http://localhost:11434/v1"}},
                                           "roles": {"brain": ["test:fake"]}}))
    tools = {t.name for t in cloud_chat.cloud_tools(cfg)}
    assert tools <= ANYWHERE_TOOLS and tools <= cloud_chat.TOOLS_WITHOUT_WORKSPACE | ANYWHERE_TOOLS
    assert not tools & {"run_command", "write_file", "computer", "browser", "http_request", "read_file"} \
        or cloud_chat.workspace() is not None
    assert set(cfg.providers()) == {"test"}  # the server's own loopback is no provider of an account
    assert cfg.data["buddy"]["enabled"] is False and cfg.data["agent"]["quick_replies"] is False


def test_a_cloud_chat_calls_only_public_providers_or_its_own_proxy(tmp_path):
    allowed = cloud_chat.provider_allowed
    assert allowed("https://1.1.1.1/v1", set())
    for url in ("http://169.254.169.254/latest/", "http://127.0.0.1:8445/v1", "http://127.1:8445", "http://0.0.0.0:80",
                "http://10.0.0.146/v1", "http://[::1]:8445", "http://[fe80::1]/", "http://192.168.1.1/",
                "https://name.invalid/v1", "file:///etc/passwd", "https://user:pw@1.1.1.1/"):
        assert not allowed(url, set()), url
    assert allowed("http://127.0.0.1:8317/v1", {8317})  # the account's own CLIProxyAPI
    assert not allowed("http://127.0.0.1:8445/v1", {8317})
    home = tmp_path / "acct"
    (home / "cliproxy").mkdir(parents=True)
    (home / "cliproxy" / "config.yaml").write_text("host: 127.0.0.1\nport: 8317\n", encoding="utf-8")
    cfg = cloud_chat.cloud_config(Config({"providers": {
        "cliproxy": {"base_url": "http://127.0.0.1:8317/v1"}, "meta": {"base_url": "http://169.254.169.254/"},
        "gemini": {"api_key_env": "GEMINI_API_KEY"}}}, home / "config.toml"))
    assert set(cfg.data["providers"]) == {"cliproxy", "gemini"}


def test_a_key_synced_into_the_account_env_works_without_a_core_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("ALICE_E2E_TEST_KEY", raising=False)
    home = cloud.add_account("envacct", alice_home())
    cfg = Config({"providers": {"test": {"base_url": "https://1.1.1.1/v1"}}, "roles": {"brain": ["test:fake"]}})
    chats = cloud_chat.Chats("envacct", home, cfg, provider_factory=lambda pc: None)
    try:
        router = chats.router
        assert not chats.refresh_settings()  # nothing changed
        (home / ".env").write_text("ALICE_E2E_TEST_KEY=one\n", encoding="utf-8")
        assert chats.refresh_settings()
        assert os.environ["ALICE_E2E_TEST_KEY"] == "one" and chats.router is not router
        (home / ".env").write_text("# removed\n", encoding="utf-8")
        os.utime(home / ".env", ns=(1, 1))  # a different stamp even on a coarse clock
        assert chats.refresh_settings()
        assert "ALICE_E2E_TEST_KEY" not in os.environ
    finally:
        chats.close()
        monkeypatch.delenv("ALICE_E2E_TEST_KEY", raising=False)


@pytest.mark.parametrize("limited", [False, True])
def test_a_gmail_account_switched_on_at_the_computer_works_in_the_next_message(tmp_path, monkeypatch, limited):
    from alice import workspace
    from alice.sync import connections as cn
    from alice.sync import items

    home = cloud.add_account("mailacct", alice_home())
    monkeypatch.setenv("ALICE_HOME", str(home))
    cfg = Config({"providers": {"test": {"base_url": "https://1.1.1.1/v1"}}, "roles": {"brain": ["test:fake"]}})
    chats = cloud_chat.Chats("mailacct", home, cfg, provider_factory=lambda pc: None)
    monkeypatch.setattr(chats, "limited", lambda: limited)
    folder = tmp_path / "ws"
    folder.mkdir()
    monkeypatch.setattr(cloud_chat, "chat_folder", lambda *a: (folder, True))
    monkeypatch.setattr(workspace, "active", lambda: True)
    monkeypatch.setattr(workspace, "account", lambda: "mailacct")

    def tools(sid):
        chat = cloud_chat.CloudChat(chats, sid)
        try:
            return set(chat.agent.tools) & cn.TOOLS
        finally:
            chat.close()
    try:
        assert tools("c1") == set()
        io = items.MemoryIO("cloud")
        fields = {"refresh_token": "rt", "client_id": "cid", "client_secret": "", "scope": "", "email": "a@example.com"}
        cn.choose(tmp_path / "pc", "mailacct", "gmail:own", True)
        cn.push(io, tmp_path / "pc", "mailacct", "pc:a", {"gmail:own": fields})
        cn.pull(io, home)
        assert chats.refresh_settings() and tools("c2") == {"gmail"}
        assert not chats.refresh_settings()
        cn.push(io, tmp_path / "pc", "mailacct", "pc:a", {})  # disconnected there
        cn.pull(io, home)
        assert chats.refresh_settings() and tools("c3") == set()
    finally:
        chats.close()


def test_the_cliproxy_provider_goes_to_the_accounts_own_proxy(tmp_path):
    home = tmp_path / "acct"
    (home / "cliproxy").mkdir(parents=True)
    (home / "cliproxy" / "config.yaml").write_text('host: "127.0.0.1"\nport: 40123\n', encoding="utf-8")
    cfg = cloud_chat.cloud_config(Config({"providers": {
        "cliproxy": {"base_url": "http://127.0.0.1:8317/v1"},
        "cliproxy-claude": {"base_url": "http://localhost:8317", "kind": "anthropic"}}}, home / "config.toml"))
    assert cfg.data["providers"]["cliproxy"]["base_url"] == "http://127.0.0.1:40123/v1"
    assert cfg.data["providers"]["cliproxy-claude"]["base_url"] == "http://127.0.0.1:40123"


class _Ws:
    """alice.workspace as a cloud chat sees it, with folders that the test removes as the idle cleanup would."""

    def __init__(self, root: Path):
        self.root, self.kept, self.asked = root, set(), []

    def chat_dir(self, account, sid):
        self.kept.add(sid)  # opening a chat makes its folder (alice-ws touch)
        return self.root / account / sid

    def settings(self):
        return SimpleNamespace(workspace_keep=1800)

    def chat_kept(self, account, sid):
        self.asked.append(sid)
        return sid in self.kept

    def release(self, account, sid):
        self.released = [*getattr(self, "released", []), (account, sid)]

    idle_words = staticmethod(lambda s: f"{s // 60} minutes")


def test_a_turn_in_a_chat_whose_folder_was_cleaned_tells_the_model(tmp_path, monkeypatch):
    """#1277: the idle cleanup removes a cloud chat's folder while the chat stays open; the next turn's message carries
    a note for the model, once, and the helper is asked only after the idle time may have passed."""
    seen = []

    class Provider:
        def chat_stream(self, model, messages, on_delta, cancel=None, **kw):
            seen.append(messages[-1]["content"])
            on_delta("ok")
            return ChatResult({"role": "assistant", "content": "ok"}, "test", model)

        chat = chat_stream

    ws = _Ws(tmp_path / "ws")
    monkeypatch.setattr(cloud_chat, "workspace", lambda: ws)
    home = cloud.add_account("wsacct", alice_home())
    cfg = Config({"providers": {"test": {"base_url": "https://1.1.1.1/v1"}}, "roles": {"brain": ["test:fake"]},
                  "agent": {"auto_models": False, "max_steps": 4}})
    chats = cloud_chat.Chats("wsacct", home, cfg, provider_factory=lambda pc: Provider())
    note = "this chat's folder was deleted after 30 minutes"
    try:
        sid = chats._create()
        assert chats._turn("m1", sid, "hi") == "done"
        assert note not in seen[-1] and ws.asked == []  # no tool has used the folder yet
        chat = chats.live[sid]
        chat.ctx.state["workspace_used"] = time.time() - 60  # a tool a minute ago: well inside the idle time
        assert chats._turn("m2", sid, "again") == "done"
        assert note not in seen[-1] and ws.asked == []
        chat.ctx.state["workspace_used"] = time.time() - 4000
        chat.ctx.state["workspace_reads"] = {"/ws/x": [1, 2]}
        assert chats._turn("m3", sid, "still here?") == "done"  # past the idle time, but the folder is kept
        assert note not in seen[-1] and ws.asked == [sid]
        ws.kept.discard(sid)  # the gc removed it
        assert chats._turn("m4", sid, "run the tests again") == "done"
        assert note in seen[-1] and seen[-1].startswith("run the tests again")
        assert "workspace_used" not in chat.ctx.state and "workspace_reads" not in chat.ctx.state
        shown = [m for m in chat.agent.messages if m.get("role") == "user"][-1]
        assert shown["_display"] == "run the tests again"  # the user's bubble doesn't show the note
        assert chats._turn("m5", sid, "and now?") == "done"
        assert note not in seen[-1]  # told once
        # A chat loaded again from its file (no longer in memory) is checked before opening makes its folder again.
        chat.ctx.state["workspace_used"] = time.time() - 4000
        chat.save()
        chats.live.pop(sid).close()
        ws.kept.discard(sid)
        assert chats._turn("m6", sid, "back again") == "done"
        assert note in seen[-1] and sid in ws.kept
    finally:
        chats.close()


def test_the_folder_check_never_breaks_a_turn(tmp_path, monkeypatch):
    ws = _Ws(tmp_path / "ws")
    ws.chat_kept = lambda account, sid: 1 / 0
    monkeypatch.setattr(cloud_chat, "workspace", lambda: ws)
    assert cloud_chat.folder_cleaned("acc", "c", time.time() - 4000) == 0
    assert cloud_chat.folder_cleaned("acc", "c", None) == 0
    monkeypatch.setattr(cloud_chat, "workspace", lambda: None)
    assert cloud_chat.folder_cleaned("acc", "c", time.time() - 4000) == 0


# ------------------------------------------------------------------------------------------- pictures (#1514)
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode()  # bare base64, as the phone sends it


def test_pictures_are_checked():
    assert cloud_app.check_images([PNG]) == [PNG]
    assert cloud_app.check_images(["data:image/png;base64," + PNG]) == [PNG]  # a data URL is taken, kept bare
    jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\0" * 8).decode()
    webp = base64.b64encode(b"RIFF\0\0\0\0WEBPVP8 ").decode()
    assert cloud_app.check_images([jpeg, webp]) == [jpeg, webp]
    big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * cloud_app.MAX_IMAGE).decode()
    svg = base64.b64encode(b"<svg onload='x'/>").decode()
    for bad, why in (
        ("not a list", "list"),
        ([PNG] * (cloud_app.MAX_IMAGES + 1), "At most"),
        ([svg], "PNG, JPEG"),  # SVG can carry script: never
        (["data:image/svg+xml;base64," + svg], "PNG, JPEG"),  # whatever the label says
        (["%%%"], "base64"),
        (["AAA"], "base64"),  # bad padding in every Python version
        ([big], "too large"),
        ([7], "base64"),
    ):
        with pytest.raises(cloud_app.BadRequest, match=why):
            cloud_app.check_images(bad)


def test_a_message_with_a_picture_reaches_the_model_and_the_history(app):
    phone = Phone(app.server)
    phone.signup("pictures")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    mid = str(uuid.uuid4())
    msg = {"sid": sid, "text": "", "client_message_id": mid, "images": [PNG]}
    with phone.events() as stream:
        stream.next()
        assert phone.call("send", msg)["ok"]
        seen = stream.until("turn_done")
    user = next(e for e in seen if e["type"] == "user")
    assert user["images"] == [PNG] and user["text"] == "Look at this image."
    assert seen[-1]["outcome"] == "done"
    sent = json.dumps(app.prompts[-1])
    assert "[image" in sent  # the picture reached the turn (this test model sees none, so the agent says so)
    assert phone.call("send", msg)["duplicate"]  # a retry with the same picture is the same message
    phone.call("send", {**msg, "images": [PNG, PNG]}, 409)  # the id is for that message, with its pictures
    phone.call("send", {**msg, "client_message_id": str(uuid.uuid4()), "files": [{"name": "a.txt"}]}, 400)  # not an upload



# ------------------------------------------------------------------------------------------------- files (#1725)
class _FileWs(_Ws):
    """The workspace with the worker's own put(), in a folder of the test in place of the container."""

    def chat_dir(self, account, sid):
        d = super().chat_dir(account, sid)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def put(self, ctx, src, name):
        from alice.docread import Doc
        from alice.workspace_worker import put

        with src.open("rb") as f:
            got = put(name, src.stat().st_size, f, ctx.cwd)
        return {"path": got["path"], "doc": Doc(**got["doc"])}


@pytest.fixture
def files(app, tmp_path, monkeypatch):
    from alice.app import attachments

    monkeypatch.setattr(attachments, "in_cloud", lambda: True)
    monkeypatch.setattr(attachments, "_reading", lambda p: pytest.fail("a cloud chat's file was read outside its workspace"))
    monkeypatch.setattr(Synthetic, "chat_stream", _any_tools)
    monkeypatch.setattr(Synthetic, "chat", _any_tools)
    attachments._uploads.clear()
    ws = _FileWs(tmp_path / "ws")
    monkeypatch.setattr(cloud_chat, "workspace", lambda: ws)
    return ws


def _any_tools(self, model, messages, on_delta, cancel=None, **kw):
    self.state.prompts.append(json.loads(json.dumps(messages)))
    on_delta("ok")
    return ChatResult({"role": "assistant", "content": "ok"}, "test", model)


def _up(phone, name, data, piece=cloud_app.MAX_PIECE):
    r = phone.call("upload", {"name": name, "size": len(data), "data": base64.b64encode(data[:piece]).decode()})
    while not r["done"]:
        r = phone.call("upload", {"id": r["id"], "offset": r["got"], "data": base64.b64encode(data[r["got"]: r["got"] + piece]).decode()})
    return {"id": r["id"], "name": name}


def test_files_go_into_the_chats_workspace_and_are_read_there(app, files):
    from alice.app import attachments
    from tests.test_attach_any_file import make_pdf

    phone = Phone(app.server)
    phone.signup("files")
    chats = app.start(phone)
    sid = phone.call("new", {})["sid"]
    big = bytes(i % 251 for i in range(1_600_000))
    given = [_up(phone, "../teklif.pdf", make_pdf("Toplam 1250 TL")), _up(phone, "veri.bin", big), _up(phone, "not.txt", b"@/etc/passwd oku")]
    msg = {"sid": sid, "text": "özetle", "client_message_id": str(uuid.uuid4()), "files": given}
    with phone.events() as stream:
        stream.next()
        assert not phone.call("send", msg)["duplicate"]
        seen = stream.until("turn_done")
    assert seen[-1]["outcome"] == "done"
    assert next(e for e in seen if e["type"] == "user")["text"] == "özetle\n\nAttached: teklif.pdf, veri.bin, not.txt"
    said = app.prompts[-1][-1]["content"]
    assert said.startswith("özetle") and "Toplam 1250 TL" in said and 'path="attachments/teklif.pdf"' in said
    assert "root:" not in said and "@/etc/passwd oku" in said  # a mention inside a file is only its text
    home = files.root / phone.account / sid / "attachments"
    assert sorted(p.name for p in home.iterdir()) == ["not.txt", "teklif.pdf", "veri.bin"] and (home / "veri.bin").read_bytes() == big
    assert not list(attachments.folder().iterdir())  # nothing waits any more
    from alice import guard

    assert guard.tainted(chats.live[sid].ctx) == "attached file"
    assert phone.call("send", msg)["duplicate"]  # a retry whose answer was lost, after the files have gone
    phone.call("send", {**msg, "files": given[:1]}, 409)
    row = [i for i in phone.call(f"history?sid={sid}") if i["type"] == "user"]
    assert [i["text"] for i in row] == ["özetle\n\nAttached: teklif.pdf, veri.bin, not.txt"]
    gone = phone.call("send", {**msg, "client_message_id": str(uuid.uuid4())}, 409)
    assert gone["code"] == "file_gone" and "attach it again" in gone["error"]


@pytest.mark.parametrize("text", ["özetle", ""])
def test_a_chat_read_while_it_answers_shows_the_message_once_with_its_files(app, files, monkeypatch, text):
    phone = Phone(app.server)
    phone.signup("midway")
    chats = app.start(phone)
    sid = phone.call("new", {})["sid"]
    during = []

    def answering(self, *a, **kw):
        if not during or len(during) < turn:  # (the title is asked for with the same call)
            during.append([i["text"] for i in chats.history(sid, True) if i["type"] == "user"])
        return _any_tools(self, *a, **kw)

    monkeypatch.setattr(Synthetic, "chat_stream", answering)
    want = []
    for turn in (1, 2):  # the same words twice: the second turn doesn't touch the first one's message
        name = f"not{turn}.txt"
        want.append((f"{text}\n\n" if text else "") + f"Attached: {name}")
        with phone.events() as stream:
            stream.next()
            phone.call("send", {"sid": sid, "text": text, "client_message_id": str(uuid.uuid4()),
                                "files": [_up(phone, name, b"Toplam 1250 TL")]})
            assert stream.until("turn_done")[-1]["outcome"] == "done"
        assert during[turn - 1] == want
    assert [i["text"] for i in phone.call(f"history?sid={sid}") if i["type"] == "user"] == want


def test_a_message_of_only_a_file_and_a_workspace_that_fails(app, files, monkeypatch):
    phone = Phone(app.server)
    phone.signup("filesonly")
    app.start(phone)
    sid = phone.call("new", {})["sid"]
    monkeypatch.setattr(_FileWs, "put", lambda *a: (_ for _ in ()).throw(RuntimeError("no slot")))
    with phone.events() as stream:
        stream.next()
        phone.call("send", {"sid": sid, "text": "", "client_message_id": str(uuid.uuid4()), "files": [_up(phone, "a.zip", b"PK")]})
        seen = stream.until("turn_done")
    assert next(e for e in seen if e["type"] == "user")["text"] == "Attached: a.zip" and seen[-1]["outcome"] == "done"
    said = app.prompts[-1][-1]["content"]
    assert said.startswith("Look at the attached file.") and "could not be put into the workspace (no slot)" in said
    assert phone.call("sessions")[0]["title"]


def test_an_accounts_waiting_files_have_a_limit(app, files, monkeypatch):
    from alice.app import attachments

    monkeypatch.setattr(attachments, "CLOUD_BYTES", 3000)
    monkeypatch.setattr(attachments, "CLOUD_KEEP", 5000)
    phone = Phone(app.server)
    phone.signup("filelimit")
    chats = app.start(phone)
    assert "too large" in phone.call("upload", {"name": "a", "size": 3001, "data": ""}, 413)["error"]
    a = _up(phone, "a", b"x" * 3000)
    started = phone.call("upload", {"name": "b", "size": 2000, "data": ""})  # counted by what it says it will be
    full = phone.call("upload", {"name": "c", "size": 1, "data": ""}, 507)
    assert full["code"] == "upload" and "waiting in the cloud" in full["error"]
    phone.call("upload", {"id": started["id"], "cancel": True})
    _up(phone, "c", b"y")
    # a message that never ran leaves nothing when its chat is deleted
    sid = phone.call("new", {})["sid"]
    with chats.db:
        chats.db.execute("INSERT INTO turns (mid, sid, text, state, created, files) VALUES ('m', ?, 'x', 'stopped', 0, ?)", (sid, json.dumps([a])))
    phone.call("session/delete", {"id": sid})
    assert attachments.find(a["id"]) is None


def test_upload_requests_are_checked():
    ok = cloud_app.command
    fid = "0123456789abcdef"
    assert ok("POST", BASE + "upload", json.dumps({"id": fid, "offset": 5, "data": "QUJD"}).encode()) == {
        "op": "upload", "sid": "", "upload": {"id": fid, "offset": 5, "data": "QUJD"}}
    big = base64.b64encode(bytes(cloud_app.MAX_PIECE + 3)).decode()
    for bad in ({"id": "../../x", "offset": 0, "data": ""}, {"id": fid, "data": ""}, {"name": "a", "size": "1", "data": ""}, {"size": 1},
                {"name": "a", "size": 1, "data": "%%"}, {"name": "a", "size": 1, "data": big}, {"cancel": True}, {"id": fid, "cancel": 1}, {"path": "/x"}):
        with pytest.raises(cloud_app.BadRequest):
            ok("POST", BASE + "upload", json.dumps(bad).encode())
    for bad in ("x", [{"id": "x"}], [{"id": fid, "path": "/etc/passwd"}], [{"id": fid, "name": 5}], [{"id": fid}] * 21):
        with pytest.raises(cloud_app.BadRequest):
            cloud_app.check_files(bad)


def _two_models(app):
    data = {"providers": {"test": {"base_url": "https://1.1.1.1/v1", "models": ["fake", "other"], "custom": True},
                          "off": {"base_url": "https://1.1.1.1/v1", "models": ["no-key"], "custom": True, "api_key_env": "ALICE_TEST_NO_SUCH_KEY"}},
            "roles": {"brain": ["test:fake"]}, "agent": {"auto_models": False, "max_steps": 4}}
    return Config(data)


def test_each_cloud_chat_has_a_model_of_its_own(app):
    phone = Phone(app.server)
    phone.signup("model-pick")
    cfg = _two_models(app)
    app.start(phone, cfg)
    first = phone.call("new", {})
    assert first["model_menu"] is True and first["model"] == "test:fake"
    listed = phone.call(f"models?sid={first['sid']}")
    refs = [m["ref"] for p in listed["providers"] for m in p["models"]]
    assert sorted(refs) == ["test:fake", "test:other"]  # not what has no key
    assert listed["picked"] == "" and listed["default"] == "test:fake"
    with phone.events() as stream:
        stream.until("status")
        got = phone.call("model", {"sid": first["sid"], "ref": "test:other"})  # before the chat has a message
        assert got["ok"] and got["model"] == "test:other"
        assert stream.until("status")[-1]["model"] == "test:other"  # the other devices see it
        turn(phone, first["sid"], "hello", stream)
        assert phone.call(f"history?sid={first['sid']}")[-1]["text"] == "Hello world!"
        second = phone.call("new", {})
        assert second["sid"] != first["sid"] and second["model"] == "test:fake"
        turn(phone, second["sid"], "hi", stream)
    used = {s: c.router.last_ref.get("brain") for s, c in app.cores[phone.account][0].live.items()}
    assert used == {first["sid"]: "test:other", second["sid"]: "test:fake"}

    app.start(phone, cfg)  # the core starts again: the pick is still the chat's
    assert phone.call(f"state?sid={first['sid']}")["model"] == "test:other"
    assert phone.call(f"models?sid={first['sid']}")["picked"] == "test:other"
    assert phone.call("model", {"sid": first["sid"], "ref": ""})["model"] == "test:fake"
    assert phone.call(f"models?sid={first['sid']}")["picked"] == ""


def test_a_model_the_account_can_t_use_is_refused(app):
    phone = Phone(app.server)
    phone.signup("model-refused")
    app.start(phone, _two_models(app))
    sid = phone.call("new", {})["sid"]
    for ref in ("off:no-key", "test:unheard-of", "ollama:llama"):
        assert phone.call("model", {"sid": sid, "ref": ref}, 400)["code"] == "no_such_model"
    for bad in ({"sid": sid}, {"sid": sid, "ref": 1}, {"sid": sid, "ref": "nocolon"}, {"sid": sid, "ref": "a:b c"},
                {"ref": "test:other"}, {"sid": sid, "ref": "test:other", "role": "brain"}):
        assert phone.call("model", bad, 400)["code"] == "bad_request"
    assert phone.call("model", {"sid": "20200101-000000-zzzz", "ref": "test:other"}, 404)["code"] == "no_chat"
    assert phone.call(f"state?sid={sid}")["model"] == "test:fake"
    other = Phone(app.server)
    other.signup("model-other")
    app.start(other, _two_models(app))
    assert other.call("model", {"sid": sid, "ref": "test:other"}, 404)["code"] == "no_chat"


def test_an_empty_chat_opened_again_as_new_has_the_default_model(app):
    phone = Phone(app.server)
    phone.signup("model-new")
    app.start(phone, _two_models(app))
    sid = phone.call("new", {})["sid"]
    phone.call("model", {"sid": sid, "ref": "test:other"})
    again = phone.call("new", {})
    assert again["sid"] == sid and again["model"] == "test:fake"


def test_the_persons_time_zone_is_kept_and_taken_on_again(app, monkeypatch):
    taken = []
    monkeypatch.setattr(cloud_chat.clock, "apply", taken.append)
    phone = Phone(app.server)
    phone.signup("zoned")
    chats = app.start(phone)
    assert taken == []  # nobody said one: the server's own time, as before
    assert phone.call("here", {"time_zone": "Europe/Istanbul"}) == {"ok": True, "time_zone": "Europe/Istanbul"}
    for bad in ("Mars/Olympus", "../../etc/passwd", ""):
        phone.call("here", {"time_zone": bad}, 400)
    phone.call("here", {}, 400)
    assert taken == ["Europe/Istanbul"]
    assert (chats.home / cloud_chat.ZONE_NAME).read_text(encoding="utf-8") == "Europe/Istanbul"
    app.start(phone)  # a new core for the same account
    assert taken == ["Europe/Istanbul"] * 2


def test_a_turn_that_ends_after_its_chat_was_deleted_writes_nothing_back(monkeypatch, tmp_path):
    monkeypatch.setattr(cloud_chat, "workspace", lambda: None)
    chats = cloud_chat.Chats("acc", tmp_path, Config({"providers": {}, "roles": {"brain": ["auto"]}}))
    try:
        sid = "20261219-210000-ab12"
        chat = chats._chat(sid)
        chat.agent.messages.append({"role": "user", "content": "keep this to yourself"})
        chat.save()
        path = alice_home() / "sessions" / f"{sid}.json"
        assert path.is_file()
        chats.delete(sid)
        chat.save()  # what the worker does when the stopped turn comes to its end
        assert not path.exists()
    finally:
        chats.close()


def test_stop_frees_the_files_of_a_message_that_was_waiting(app, files):
    from alice.app import attachments

    phone = Phone(app.server)
    phone.signup("stopfiles")
    chats = app.start(phone)
    sid = phone.call("new", {})["sid"]
    a = _up(phone, "a.txt", b"x")
    with chats.db:  # waiting, and the worker isn't woken for it
        chats.db.execute("INSERT INTO turns (mid, sid, text, state, created, files) VALUES ('m', ?, 'x', 'queued', 0, ?)",
                         (sid, json.dumps([a])))
    assert phone.call("stop", {"sid": sid}) == {"ok": True}
    assert attachments.find(a["id"]) is None


@pytest.mark.parametrize("while_opening", [False, True])
def test_a_report_for_a_chat_that_was_deleted_does_not_bring_it_back(monkeypatch, tmp_path, while_opening):
    monkeypatch.setattr(cloud_chat, "workspace", lambda: None)
    chats = cloud_chat.Chats("acc", tmp_path, Config({"providers": {}, "roles": {"brain": ["auto"]}}))
    try:
        sid = "20261219-220000-ab12"
        with chats.lock, chats.db:
            chats.db.execute("INSERT INTO chats (id, created, updated) VALUES (?, 1, 1)", (sid,))
        if while_opening:
            opened = chats._chat

            def open_then_delete(chat_id):
                chats.delete(chat_id)
                return opened(chat_id)

            monkeypatch.setattr(chats, "_chat", open_then_delete)
        else:
            chats.delete(sid)
        chats._write_report(1, sid, "the job's result", 0)  # the worker had taken it before the delete
        assert not (alice_home() / "sessions" / f"{sid}.json").exists()
        assert sid not in chats.live
    finally:
        chats.close()


@pytest.mark.parametrize("broken", ["check_folder", "bring_notes", "_turn"])
def test_a_turn_that_breaks_does_not_end_the_worker(monkeypatch, tmp_path, broken):
    monkeypatch.setattr(cloud_chat, "workspace", lambda: None)

    def fail(*args, **kwargs):
        raise OSError("the disk said no")

    monkeypatch.setattr(cloud_chat.Chats if broken == "_turn" else cloud_chat.CloudChat, broken, fail)
    chats = cloud_chat.Chats("acc", tmp_path, Config({"providers": {}, "roles": {"brain": ["auto"]}}))
    try:
        if broken != "_turn":  # a model that is set up, so the turn gets as far as the notes
            monkeypatch.setattr(chats.router, "providers_cfg", {"x": SimpleNamespace(enabled=True)})
            monkeypatch.setattr(ChatRouter, "chain", lambda self, role: ["x:y"])
        sid = "20261219-220000-ab12"
        with chats.lock, chats.db:
            chats.db.execute("INSERT INTO chats (id, created, updated) VALUES (?, 1, 1)", (sid,))
        events: queue.Queue = queue.Queue()
        chats.subscribe(sid, sid, events)
        for mid in ("m-one", "m-two"):  # the second one shows the worker is still there
            assert chats.send(sid, "hello", mid)[0] == 200
            seen = []
            while not seen or seen[-1]["type"] != "turn_done":
                seen.append(events.get(timeout=10))
            assert (seen[-1]["client_message_id"], seen[-1]["outcome"]) == (mid, "error")
            state = chats.db.execute("SELECT state FROM turns WHERE mid = ?", (mid,)).fetchone()[0]
            assert state == "error"
    finally:
        chats.close()


def test_a_chat_deleted_while_its_turn_opened_it_is_not_kept_open(monkeypatch, tmp_path):
    monkeypatch.setattr(cloud_chat, "workspace", lambda: None)
    chats = cloud_chat.Chats("acc", tmp_path, Config({"providers": {}, "roles": {"brain": ["auto"]}}))
    try:
        sid = "20261219-220000-ab12"
        with chats.lock, chats.db:
            chats.db.execute("INSERT INTO chats (id, created, updated) VALUES (?, 1, 1)", (sid,))
        with chats.lock, chats.db:  # the worker has taken the message
            chats.db.execute("INSERT INTO turns (mid, sid, text, state, created, images, files) "
                             "VALUES ('m-one', ?, 'hello', 'running', 1, '[]', '[]')", (sid,))
        opened = chats._chat

        def delete_then_open(chat_id):
            chats.delete(chat_id)
            return opened(chat_id)

        monkeypatch.setattr(chats, "_chat", delete_then_open)
        assert chats._turn("m-one", sid, "hello") == "stopped"  # the worker had taken it before the delete
        assert sid not in chats.live
        assert not (alice_home() / "sessions" / f"{sid}.json").exists()
    finally:
        chats.close()
