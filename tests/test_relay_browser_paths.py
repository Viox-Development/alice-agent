"""alice/app/relay.py and alice/app/builtin_browser.py: a connection that fails even to close, a dead leftover
browser, and a renderer check that breaks in an unexpected way."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

from alice.app import builtin_browser as bbm
from alice.app import relay


class Recorder(relay.RelayClient):
    def __init__(self):
        super().__init__("https://alice-relay.example.workers.dev", "k" * 32, 1)
        self.out = []

    def _send(self, obj):
        self.out.append(obj)
        return True


def test_forward_reports_the_failure_in_english_even_when_closing_fails(monkeypatch):
    class Conn:
        def __init__(self, host, port, timeout=None):
            pass

        def request(self, *a, **kw):
            raise ConnectionRefusedError("refused")

        def close(self):
            raise OSError("already broken")

    monkeypatch.setattr(relay, "http", SimpleNamespace(client=SimpleNamespace(HTTPConnection=Conn)))
    client = Recorder()
    r = relay._Req("7", "GET", "/api/status", {})
    client._reqs["7"] = r
    client._forward(r)
    head, data, end = client.out
    assert head["s"] == 502 and end == {"t": "end", "rid": "7"} and "7" not in client._reqs
    assert json.loads(base64.b64decode(data["b"])) == {"ok": False, "error": "computer: refused"}


def test_a_dead_leftover_browser_is_killed_and_nothing_is_adopted(monkeypatch, tmp_path):
    killed = []
    monkeypatch.setattr(bbm, "_headless_browsers", lambda profile: [(9440, 440), (9441, 441)])
    monkeypatch.setattr(bbm, "_kill_tree", killed.append)
    b = bbm.BuiltinBrowser(profile=tmp_path / "builtin-browser")

    def http(path, method="GET"):
        raise ConnectionRefusedError(b.port)

    monkeypatch.setattr(b, "_http", http)
    assert b._adopt_orphan() is False
    assert killed == [440, 441] and b.attached_pid == 0


def test_renders_is_false_when_the_page_connection_breaks_unexpectedly(monkeypatch, tmp_path):
    b = bbm.BuiltinBrowser(profile=tmp_path / "builtin-browser")
    monkeypatch.setattr(b, "_http", lambda path, method="GET": [{"type": "page", "webSocketDebuggerUrl": "ws://x"}])

    def broken(url, enable=True):
        raise ValueError("bad handshake")

    monkeypatch.setattr(bbm, "CDPPage", broken)
    assert b._renders() is False
