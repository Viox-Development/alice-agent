"""Relay forwarding when things go wrong part-way: the local server stops mid-answer, or a message is broken."""
from __future__ import annotations

import base64
import http.server
import json
import threading

import pytest

from alice.app import relay


class Recorder(relay.RelayClient):
    def __init__(self, port=1):
        super().__init__("https://alice-relay.ornek.workers.dev", "k" * 32, port)
        self.out = []

    def _send(self, obj):
        self.out.append(obj)
        return True


@pytest.fixture
def server_that_stops_mid_answer():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server naming
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", "2000")  # promises more than it sends
            self.end_headers()
            self.wfile.write(b"j" * 1000)
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_failure_after_the_head_does_not_append_an_error_to_the_body(server_that_stops_mid_answer):
    client = Recorder(server_that_stops_mid_answer)
    client._forward(relay._Req("1", "GET", "/api/remote/screen", {}))
    kinds = [m["t"] for m in client.out]
    assert kinds.count("head") == 1 and client.out[0]["s"] == 200  # before: a second head with 502
    body = b"".join(base64.b64decode(m["b"]) for m in client.out if m["t"] == "data")
    assert body == b"j" * 1000  # before: the image bytes followed by {"ok": false, "error": ...}
    assert client.out[-1] == {"t": "end", "rid": "1"}


@pytest.mark.parametrize("raw", ["[1, 2]", "5", '"req"', "null"])
def test_a_message_that_is_not_an_object_is_ignored(raw):
    client = Recorder()
    client._on_message(raw)  # before: AttributeError, which dropped the link and every pending request
    assert client.out == [] and client._reqs == {}


def test_a_broken_body_chunk_answers_400_and_drops_only_that_request(monkeypatch):
    client = Recorder()
    forwarded = []
    monkeypatch.setattr(client, "_forward", forwarded.append)
    client._on_message(json.dumps({"t": "req", "rid": "a", "m": "POST", "p": "/api/x"}))
    client._on_message(json.dumps({"t": "req", "rid": "b", "m": "POST", "p": "/api/y"}))
    client._on_message(json.dumps({"t": "body", "rid": "a", "b": "not base64!"}))  # before: binascii.Error
    head, data, end = client.out
    assert head == {"t": "head", "rid": "a", "s": 400, "h": {"Content-Type": "application/json"}}
    assert json.loads(base64.b64decode(data["b"])) == {"ok": False, "error": "bad request body"}
    assert end == {"t": "end", "rid": "a"}
    assert list(client._reqs) == ["b"]
    client._on_message(json.dumps({"t": "bend", "rid": "a"}))  # the rest of the broken request is ignored
    client._on_message(json.dumps({"t": "body", "rid": "b", "b": base64.b64encode(b"ok").decode()}))
    assert bytes(client._reqs["b"].body) == b"ok" and forwarded == []


def test_loop_survives_a_stray_message(monkeypatch):
    logs = []
    client = relay.RelayClient("https://alice-relay.ornek.workers.dev", "k" * 32, 1, log=logs.append)

    class WS:
        script = ["[]", '{"t": "cancel", "rid": "x"}']

        def recv(self, timeout=None):
            if self.script:
                return self.script.pop(0)
            client._stop.set()
            raise TimeoutError

        def send(self, text):
            pass

        def close(self):
            pass

    client._connect = lambda url, key: WS()
    client.start()
    client.thread.join(5)
    assert logs == ["connected to the relay server"]  # before: "relay connection dropped: 'list' object ..."
