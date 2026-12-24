"""The PC's side of the gateway (#1050 step 6): requests from the user's other devices, answered through the
account server."""

from __future__ import annotations

import base64
import http.server
import json
import threading
import time

import pytest

from alice.app import gatewaybridge as gb
from tests.test_account_client import Server, add, sign_up
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(gb, "alice_home", lambda: tmp_path / "home")
    return tmp_path / "home"


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


@pytest.fixture
def pair(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    pc = add(server, tmp_path, phone, secret, "pc", kind="pc")
    return phone, pc


def request(rid="r1", m="GET", p="/api/state", h=None, b=b""):
    return json.dumps({"rid": rid, "m": m, "p": p, "h": h or {}, "b": base64.b64encode(b).decode()}).encode()


def replies(phone, rid="r1", rounds=50):
    """The answer chunks for rid, in order, once the last one has come."""
    got: list[dict] = []
    for _ in range(rounds):
        opened, _refused = phone.receive(wait=0)
        got += [json.loads(o.payload) for o in opened if o.kind == "reply"]
        if any(r["end"] for r in got if r["rid"] == rid):
            return sorted((r for r in got if r["rid"] == rid), key=lambda r: r["n"])
        time.sleep(0.02)
    raise AssertionError("no full answer")


class Recorder:
    def __init__(self, status=200, headers=None, chunks=(b'{"ok": true}',), fail=None, gate=None):
        self.calls: list[tuple] = []
        self.status, self.headers, self.chunks, self.fail, self.gate = status, headers, chunks, fail, gate

    def __call__(self, method, path, headers, body, stream):
        self.calls.append((method, path, headers, body, stream))
        if self.fail:
            raise self.fail

        def it():
            for c in self.chunks:
                if self.gate is not None:
                    self.gate.wait(5)
                yield c

        return self.status, self.headers or {"Content-Type": "application/json", "Set-Cookie": "x=1"}, it()


def bridge(pc, forward, on=True):
    return gb.GatewayBridge(lambda: pc, forward, is_on=lambda: on)


def test_a_request_from_the_phone_is_answered(pair):
    phone, pc = pair
    rec = Recorder()
    b = bridge(pc, rec)
    phone.send(pc.keys.device_id, "message", request(h={"Accept": "application/json", "Cookie": "steal",
                                                        "X-Alice-Token": "mine", "Host": "evil"}, b=b"hi"))
    ok = b.poll_once(pc, wait=0)
    assert ok
    answer = replies(phone)
    assert answer[0]["s"] == 200
    assert "Set-Cookie" not in answer[0]["h"]
    assert b"".join(base64.b64decode(r["b"]) for r in answer) == b'{"ok": true}'
    assert rec.calls == [("GET", "/api/state", {"Accept": "application/json"}, b"hi", False)]
    for _ in range(100):  # the log line is written just after the last chunk goes out
        lines = gb.recent()
        if lines:
            break
        time.sleep(0.02)
    assert lines[-1].endswith("GET /api/state 200")


def test_long_answers_and_streams_come_in_chunks(pair, monkeypatch):
    phone, pc = pair
    monkeypatch.setattr(gb, "CHUNK", 4)
    b = bridge(pc, Recorder(chunks=(b"abc", b"def", b"ghi")))
    phone.send(pc.keys.device_id, "message", request())
    b.poll_once(pc, wait=0)
    answer = replies(phone)
    assert len(answer) > 1
    assert b"".join(base64.b64decode(r["b"]) for r in answer) == b"abcdefghi"
    stream = Recorder(chunks=(b"data: 1\n\n",))
    b2 = bridge(pc, stream)
    phone.send(pc.keys.device_id, "message", request(rid="s", p="/api/events"))
    b2.poll_once(pc, wait=0)
    replies(phone, "s")
    assert stream.calls[0][4] is True


def test_the_end_of_an_answer_does_not_wait_for_the_next_event(pair, monkeypatch):
    """#1835: a piece that came right after the last send stayed on the PC until the stream said something again."""
    monkeypatch.setattr(gb, "STREAM_FLUSH", 0.1)
    phone, pc = pair
    more, closed = threading.Event(), threading.Event()

    def forward(method, path, headers, body, stream):
        def it():
            try:
                time.sleep(0.15)
                yield b"data: first\n\n"
                yield b"data: end\n\n"
                more.wait(20)
                yield b": ping\n\n"
            finally:
                closed.set()

        return 200, {"Content-Type": "text/event-stream"}, it()

    b = bridge(pc, forward)
    phone.send(pc.keys.device_id, "message", request(rid="s", p="/api/events"))
    b.poll_once(pc, wait=0)
    got = b""
    for _ in range(200):
        opened, _refused = phone.receive(wait=0)
        got += b"".join(base64.b64decode(json.loads(o.payload)["b"]) for o in opened)
        if b"end" in got:
            break
        time.sleep(0.02)
    assert got == b"data: first\n\ndata: end\n\n" and not more.is_set()
    phone.send(pc.keys.device_id, "stop", json.dumps({"rid": "s"}).encode())
    b.poll_once(pc, wait=0)
    for _ in range(100):  # a request that was stopped ends at once, also while the stream says nothing
        if not b._running:
            break
        time.sleep(0.02)
    assert not b._running
    more.set()
    assert closed.wait(5)


def test_a_stream_that_breaks_ends_the_answer_as_before(pair):
    def chunks():
        yield b"data: 1\n\n"
        raise OSError("connection reset")

    got = []
    with pytest.raises(OSError):
        for data in gb._with_pauses(chunks(), 5):
            got.append(data)
    assert got == [b"data: 1\n\n"]


def test_a_stop_cancels_a_running_request(pair):
    phone, pc = pair
    gate = threading.Event()
    b = bridge(pc, Recorder(chunks=(b"a", b"b"), gate=gate))
    phone.send(pc.keys.device_id, "message", request(rid="long", p="/api/events"))
    b.poll_once(pc, wait=0)
    phone.send(pc.keys.device_id, "stop", json.dumps({"rid": "long"}).encode())
    b.poll_once(pc, wait=0)
    gate.set()
    for _ in range(100):
        if not b._running:
            break
        time.sleep(0.02)
    assert not b._running


def test_the_local_server_failing_gives_a_502(pair):
    phone, pc = pair
    b = bridge(pc, Recorder(fail=OSError("down")))
    phone.send(pc.keys.device_id, "message", request())
    b.poll_once(pc, wait=0)
    answer = replies(phone)
    assert answer[0]["s"] == 502


def test_bad_requests_are_dropped(pair):
    phone, pc = pair
    rec = Recorder()
    b = bridge(pc, rec)
    for bad in (b"nope", request(m="TRACE"), request(p="http://evil/"), request(p="//evil/x"),
                request(p="/a/../b"), request(rid=""), json.dumps({"rid": "x", "m": "GET", "p": "/", "b": "%%"}).encode()):
        phone.send(pc.keys.device_id, "message", bad)
    b.poll_once(pc, wait=0)
    time.sleep(0.1)
    assert rec.calls == []


def test_busy_answers_503(pair, monkeypatch):
    phone, pc = pair
    monkeypatch.setattr(gb, "MAX_RUNNING", 1)
    gate = threading.Event()
    b = bridge(pc, Recorder(gate=gate))
    phone.send(pc.keys.device_id, "message", request(rid="a"))
    phone.send(pc.keys.device_id, "message", request(rid="b"))
    b.poll_once(pc, wait=0)
    busy = replies(phone, "b")
    gate.set()
    assert busy[0]["s"] == 503


def test_off_or_signed_out_does_nothing(pair):
    _, pc = pair
    off = bridge(pc, Recorder(), on=False)
    nothing = off._ready()
    assert nothing is None
    pc.state = "revoked"
    gone = bridge(pc, Recorder())._ready()
    assert gone is None
    pc.state = "pending"  # approved since: the bridge picks that up by itself
    back = bridge(pc, Recorder())._ready()
    assert back is pc


def test_the_setting_is_off_by_default_and_private(home):
    first = gb.enabled()
    assert first is False
    gb.set_enabled(True)
    on = gb.enabled()
    assert on is True
    mode = (home / "gateway.json").stat().st_mode & 0o777
    assert mode == 0o600 or not hasattr(__import__("os"), "getuid")


def test_the_loop_runs_and_stops(pair, monkeypatch):
    _, pc = pair
    monkeypatch.setattr(gb, "POLL_WAIT", 0)
    b = gb.GatewayBridge(lambda: pc, Recorder(), is_on=lambda: True, sleep=lambda s: time.sleep(0.01))
    b.start()
    for _ in range(100):
        if b.connected:
            break
        time.sleep(0.02)
    b.stop()
    assert b.connected


def test_local_forward_adds_the_token_and_host():
    seen: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["token"], seen["host"] = self.headers.get("X-Alice-Token"), self.headers.get("Host")
            seen["body"] = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(201)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        status, _headers, chunks = gb.local_forward(port, lambda: "tok")("POST", "/api/x", {}, b"hi", False)
        body = b"".join(chunks)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert (status, body) == (201, b"ok")
    assert seen == {"token": "tok", "host": f"127.0.0.1:{port}", "body": b"hi"}
