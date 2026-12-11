"""Remote access client paths that test_relay.py leaves out: settings, the connection loop, message handling,
forwarding errors, deploying to Cloudflare and the `alice relay` command. Everything is faked or local."""
from __future__ import annotations

import base64
import http.server
import json
import os
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from alice.app import relay
from alice.config import alice_home

URL = "https://alice-relay.ornek.workers.dev"
KEY = "k" * 32


def write_settings(data):
    p = relay.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


# ------------------------------------------------------------------------------------------- settings
def test_no_settings_file_means_off():
    assert relay.settings() is None and relay.host() == ""


@pytest.mark.parametrize("data", ["not json", {"url": "http://plain.example", "key": KEY},
                                  {"url": URL, "key": "short"}, {"key": KEY}, {}])
def test_unsafe_or_broken_settings_are_ignored(data):
    write_settings(data)
    assert relay.settings() is None


def test_settings_trim_the_trailing_slash_and_give_the_host():
    write_settings({"url": URL + "/", "key": KEY})
    assert relay.settings() == {"url": URL, "key": KEY}
    assert relay.host() == "alice-relay.ornek.workers.dev"


def test_save_settings_writes_a_private_file_and_hides_it(monkeypatch):
    hidden = []
    monkeypatch.setattr("alice.sandbox.hide_from_sandbox", lambda p: hidden.append(p) or True)
    relay.save_settings(URL + "/", KEY)
    p = relay.settings_path()
    assert json.loads(p.read_text(encoding="utf-8")) == {"url": URL, "key": KEY}
    assert hidden == [p]
    if os.name == "posix":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_save_settings_survives_chmod_and_hiding_failures(monkeypatch):
    def no_chmod(self, mode):
        raise OSError("not supported")

    def broken_hide(p):
        raise RuntimeError("no advapi32")

    monkeypatch.setattr(relay.Path, "chmod", no_chmod)
    monkeypatch.setattr("alice.sandbox.hide_from_sandbox", broken_hide)
    relay.save_settings(URL, KEY)
    assert relay.settings() == {"url": URL, "key": KEY}


# ------------------------------------------------------------------------------------------- connecting
def test_websocket_address_follows_the_scheme():
    assert relay.RelayClient(URL, KEY, 1)._ws_url() == "wss://alice-relay.ornek.workers.dev/_alice/pc"
    assert relay.RelayClient("http://localhost:8787/", KEY, 1)._ws_url() == "ws://localhost:8787/_alice/pc"


def test_open_sends_the_pc_key_to_the_relay(monkeypatch):
    seen = {}

    def connect(url, **kwargs):
        seen.update(url=url, **kwargs)
        return "ws"

    import websockets.sync.client

    monkeypatch.setattr(websockets.sync.client, "connect", connect)
    assert relay.RelayClient(URL, KEY, 1)._open() == "ws"
    assert seen["url"].endswith("/_alice/pc") and seen["additional_headers"] == {"X-Relay-Key": KEY}
    assert seen["max_size"] is None and seen["ping_interval"] is None


class ScriptedWS:
    """Answers recv() from a script: a string is a message, None a timeout, an exception a dropped connection."""

    def __init__(self, script, on_empty=None):
        self.script, self.sent, self.closed, self.on_empty = list(script), [], 0, on_empty

    def recv(self, timeout=None):
        if not self.script:
            if self.on_empty:
                self.on_empty()
            raise ConnectionError("gone")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        if item is None:
            raise TimeoutError
        return item

    def send(self, text):
        self.sent.append(text)

    def close(self):
        self.closed += 1
        raise OSError("already closed")  # close errors are ignored


def run_loop(client, timeout=5.0):
    client.start()
    client.thread.join(timeout)
    assert not client.thread.is_alive()


def test_connection_failures_back_off_and_are_logged(monkeypatch):
    logs, waits = [], []
    client = relay.RelayClient(URL, KEY, 1, log=logs.append, connect=lambda url, key: (_ for _ in ()).throw(
        OSError("no internet")))

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 8:
            client._stop.set()
        return client._stop.is_set()

    monkeypatch.setattr(client._stop, "wait", wait)
    run_loop(client)
    assert waits == [2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 120.0, 120.0]
    assert logs[0] == "relay could not connect: no internet"


def test_loop_pings_skips_pongs_handles_messages_and_cleans_up_on_drop(monkeypatch):
    logs = []
    monkeypatch.setattr(relay, "PING_EVERY", -1.0)  # ping on every pass
    client = relay.RelayClient(URL, KEY, 1, log=logs.append)
    handled = []
    monkeypatch.setattr(client, "_on_message", handled.append)
    ws = ScriptedWS([None, "pong", '{"t": "x"}'])
    client._connect = lambda url, key: ws
    pending = relay._Req("1", "GET", "/", {})
    client._reqs["1"] = pending

    def wait(seconds):
        client._stop.set()
        return True

    monkeypatch.setattr(client._stop, "wait", wait)
    run_loop(client)
    assert handled == ['{"t": "x"}']  # the pong and the timeout are not messages
    assert ws.sent.count("ping") == 3
    assert logs == ["connected to the relay server", "relay connection dropped: gone"]
    assert pending.cancelled and client._reqs == {} and not client.connected and client._ws is None
    assert ws.closed == 1


def test_stop_closes_the_socket_and_ends_quietly():
    logs = []
    client = relay.RelayClient(URL, KEY, 1, log=logs.append)
    class IdleWS:
        """Waits for messages that never come, until it is closed."""

        def __init__(self):
            self.gone, self.closed = threading.Event(), 0

        def recv(self, timeout=None):
            if self.gone.wait(min(timeout or 0.05, 0.05)):
                raise ConnectionError("closed by stop")
            raise TimeoutError

        def send(self, text):
            pass

        def close(self):
            self.closed += 1
            self.gone.set()

    ws = IdleWS()
    client._connect = lambda url, key: ws
    client.start()
    deadline = time.time() + 5
    while not client.connected and time.time() < deadline:
        time.sleep(0.01)
    client.stop()
    client.thread.join(5)
    assert not client.thread.is_alive() and ws.closed >= 1
    assert logs == ["connected to the relay server"]  # no "dropped" line for a deliberate stop


def test_stop_ignores_a_socket_that_fails_to_close():
    client = relay.RelayClient(URL, KEY, 1)
    client._ws = ScriptedWS([])
    client.stop()
    assert client._stop.is_set() and client._ws.closed == 1


def test_send_without_a_socket_or_when_it_fails():
    client = relay.RelayClient(URL, KEY, 1)
    assert client._send({"t": "end"}) is False

    class Broken:
        def send(self, text):
            raise ConnectionError("closed")

    client._ws = Broken()
    assert client._send_raw("ping") is False


# ------------------------------------------------------------------------------------------- messages
def test_messages_build_a_request_and_unknown_ones_are_ignored(monkeypatch):
    client = relay.RelayClient(URL, KEY, 1)
    forwarded = []
    monkeypatch.setattr(client, "_forward", forwarded.append)
    client._on_message("not json")
    client._on_message(json.dumps({"t": "body", "rid": "nope", "b": "eA=="}))  # unknown request: ignored
    client._on_message(json.dumps({"t": "bend", "rid": "nope"}))
    client._on_message(json.dumps({"t": "req", "rid": "7", "m": "POST", "p": "/api/x?a=1", "h": {"X-A": "1"}}))
    for part in (b"hel", b"lo"):
        client._on_message(json.dumps({"t": "body", "rid": "7", "b": base64.b64encode(part).decode()}))
    client._on_message(json.dumps({"t": "bend", "rid": "7"}))
    deadline = time.time() + 5
    while not forwarded and time.time() < deadline:
        time.sleep(0.01)
    (r,) = forwarded
    assert (r.method, r.path, r.headers, bytes(r.body)) == ("POST", "/api/x?a=1", {"X-A": "1"}, b"hello")


def test_request_defaults_and_cancel_closes_the_local_connection():
    client = relay.RelayClient(URL, KEY, 1)
    client._on_message(json.dumps({"t": "req", "rid": "9"}))
    r = client._reqs["9"]
    assert (r.method, r.path, r.headers) == ("GET", "/", {})

    class Conn:
        def close(self):
            raise OSError("already closed")

    r.conn = Conn()
    client._on_message(json.dumps({"t": "cancel", "rid": "9"}))
    assert r.cancelled and "9" not in client._reqs
    client._on_message(json.dumps({"t": "cancel", "rid": "9"}))  # twice: nothing left to cancel


# ------------------------------------------------------------------------------------------- forwarding
class Recorder(relay.RelayClient):
    def __init__(self, port):
        super().__init__(URL, KEY, port)
        self.out = []
        self.accept = True

    def _send(self, obj):
        self.out.append(obj)
        return self.accept


@pytest.fixture
def local_server():
    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server naming
            seen["headers"] = dict(self.headers)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"x" * 1000)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], seen
    srv.shutdown()
    srv.server_close()


def free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_local_server_down_gives_a_502_with_the_reason():
    client = Recorder(free_port())
    r = relay._Req("3", "GET", "/api/status", {})
    client._reqs["3"] = r
    client._forward(r)
    head, data, end = client.out
    assert head == {"t": "head", "rid": "3", "s": 502, "h": {"Content-Type": "application/json"}}
    body = json.loads(base64.b64decode(data["b"]))
    assert body["ok"] is False and body["error"].startswith("bilgisayar: ")
    assert end == {"t": "end", "rid": "3"} and "3" not in client._reqs


def test_a_cancelled_request_sends_nothing_more():
    client = Recorder(free_port())
    r = relay._Req("4", "GET", "/", {})
    r.cancelled = True
    client._forward(r)
    assert client.out == []


def test_forwarding_drops_content_length_both_ways(local_server):
    port, seen = local_server
    client = Recorder(port)
    r = relay._Req("5", "GET", "/x", {"Content-Length": "999", "X-Phone": "1"})
    client._forward(r)
    assert seen["headers"].get("X-Phone") == "1" and seen["headers"].get("Content-Length") is None
    head = client.out[0]
    assert head["s"] == 200 and "Content-Length" not in head["h"] and head["h"]["Content-Type"] == "text/plain"
    assert b"".join(base64.b64decode(m["b"]) for m in client.out if m["t"] == "data") == b"x" * 1000
    assert client.out[-1] == {"t": "end", "rid": "5"}


def test_forwarding_stops_when_the_relay_link_is_gone(local_server):
    port, _ = local_server
    client = Recorder(port)
    client.accept = False
    r = relay._Req("6", "GET", "/x", {})
    client._forward(r)
    assert [m["t"] for m in client.out] == ["head", "data", "end"]  # one failed data send ends the stream


def test_event_streams_have_no_timeout(monkeypatch):
    timeouts = []

    class Conn:
        def __init__(self, host, port, timeout=None):
            timeouts.append(timeout)

        def request(self, *a, **k):
            raise ConnectionRefusedError("down")

        def close(self):
            pass

    monkeypatch.setattr(relay.http.client, "HTTPConnection", Conn)
    client = Recorder(1)
    client._forward(relay._Req("a", "GET", "/api/events?since=3", {}))
    client._forward(relay._Req("b", "GET", "/api/status", {}))
    assert timeouts == [None, 120]


# ------------------------------------------------------------------------------------------- starting
def test_start_for_needs_settings(monkeypatch):
    assert relay.start_for(8765) is None
    write_settings({"url": URL, "key": KEY})
    hidden, started = [], []
    monkeypatch.setattr(relay, "_hide", hidden.append)
    monkeypatch.setattr(relay.RelayClient, "start", lambda self: started.append(self) or self)
    client = relay.start_for(8765)
    assert started == [client] and (client.url, client.key, client.port) == (URL, KEY, 8765)
    assert hidden == [relay.settings_path()]


# ------------------------------------------------------------------------------------------- deploying
def test_relay_folder_is_next_to_the_package():
    assert relay.relay_dir().name == "relay" and (relay.relay_dir() / "wrangler.toml").exists()


def test_npx_is_found_on_path_or_as_npx_cmd(monkeypatch):
    monkeypatch.setattr(relay.shutil, "which", lambda name: "C:/node/npx.cmd" if name == "npx.cmd" else None)
    assert relay._npx() == "C:/node/npx.cmd"


def test_npx_missing_explains_what_to_install(monkeypatch):
    monkeypatch.setattr(relay.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="Node.js"):
        relay._npx()


class Wrangler:
    """Fake `npx wrangler`: answers whoami, deploy and secret put, and records what it was given."""

    def __init__(self, whoami=(0, "you@example"), deploy=(0, "Deployed https://alice-relay.sen.workers.dev"),
                 secret=(0, "ok")):
        self.answers = {"whoami": whoami, "deploy": deploy, "secret": secret}
        self.calls = []

    def __call__(self, argv, **kwargs):
        step = argv[3]
        self.calls.append((step, kwargs))
        code, text = self.answers[step]
        return SimpleNamespace(returncode=code, stdout=text, stderr="")


@pytest.fixture
def wrangler(monkeypatch, tmp_path):
    d = tmp_path / "relay"
    d.mkdir()
    (d / "wrangler.toml").write_text("name = 'alice-relay'\n", encoding="utf-8")
    monkeypatch.setattr(relay, "relay_dir", lambda: d)
    monkeypatch.setattr(relay, "_npx", lambda: "npx")
    monkeypatch.setattr(relay, "_hide", lambda p: None)
    fake = Wrangler()
    monkeypatch.setattr(relay.subprocess, "run", fake)
    return fake


def test_deploy_needs_the_relay_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(relay, "relay_dir", lambda: tmp_path / "missing")
    with pytest.raises(SystemExit, match="relay folder not found"):
        relay.deploy(out=lambda s: None)


def test_deploy_saves_the_address_and_a_new_key(wrangler):
    out = []
    assert relay.deploy(out=out.append) == {"url": "https://alice-relay.sen.workers.dev"}
    s = relay.settings()
    assert s["url"] == "https://alice-relay.sen.workers.dev" and len(s["key"]) >= 32
    step, kwargs = wrangler.calls[2]
    assert step == "secret" and kwargs["input"] == s["key"] + "\n"  # the Worker gets the same key
    assert all(k["env"]["WRANGLER_SEND_METRICS"] == "false" for _, k in wrangler.calls)
    assert out[-1] == relay._("Ready: {url}", url="https://alice-relay.sen.workers.dev")


def test_deploy_to_the_same_address_keeps_the_key(wrangler):
    write_settings({"url": "https://alice-relay.sen.workers.dev", "key": KEY})
    relay.deploy(out=lambda s: None)
    assert relay.settings()["key"] == KEY


def test_deploy_to_a_new_address_makes_a_new_key(wrangler):
    write_settings({"url": "https://old.sen.workers.dev", "key": KEY})
    relay.deploy(out=lambda s: None)
    assert relay.settings()["key"] != KEY


@pytest.mark.parametrize("step, answer, message", [
    ("whoami", (1, "You are not authenticated"), "Not signed in to Cloudflare"),
    ("whoami", (0, "Not authenticated. Please run wrangler login"), "Not signed in to Cloudflare"),
    ("deploy", (1, "build error"), "Deploy failed"),
    ("deploy", (0, "Deployed somewhere"), "the address couldn't be read"),
    ("secret", (1, "secret error"), "Could not set the key"),
])
def test_deploy_stops_with_the_reason(wrangler, step, answer, message):
    wrangler.answers[step] = answer
    with pytest.raises(SystemExit, match=message):
        relay.deploy(out=lambda s: None)
    assert relay.settings() is None  # nothing half-saved


# ------------------------------------------------------------------------------------------- `alice relay`
def test_relay_deploy_command(monkeypatch, capsys):
    monkeypatch.setattr(relay, "deploy", lambda: {"url": URL})
    assert relay.relay_cmd(["deploy"]) == 0
    assert "scan the QR" in capsys.readouterr().out


def test_relay_off_removes_the_settings(capsys):
    write_settings({"url": URL, "key": KEY})
    assert relay.relay_cmd(["off"]) == 0
    assert not relay.settings_path().exists()
    assert relay.relay_cmd(["off"]) == 0  # already off: still fine
    assert "turned off" in capsys.readouterr().out


def test_relay_status_when_not_set_up(capsys):
    assert relay.relay_cmd([]) == 1
    assert "alice relay deploy" in capsys.readouterr().out


@pytest.mark.parametrize("pc, word", [(True, "connected"), (False, "not connected")])
def test_relay_status_asks_the_relay_whether_the_pc_is_connected(monkeypatch, capsys, pc, word):
    import urllib.request

    write_settings({"url": URL, "key": KEY})
    asked = []

    class Resp:
        def read(self):
            return json.dumps({"pc": pc}).encode()

    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: asked.append(url) or Resp())
    assert relay.relay_cmd(["status"]) == 0
    assert asked == [URL + "/_alice/status"]
    assert capsys.readouterr().out.strip().endswith(word)


def test_relay_status_when_unreachable(monkeypatch, capsys):
    import urllib.request

    write_settings({"url": URL, "key": KEY})

    def down(url, timeout):
        raise OSError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    assert relay.relay_cmd(["status"]) == 1
    assert "timed out" in capsys.readouterr().out


def test_settings_live_in_alice_home():
    assert relay.settings_path() == alice_home() / "relay.json"

