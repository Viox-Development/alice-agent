"""#575: HTTPServer.server_bind looked up the bound address's host name (socket.getfqdn) before listening. On the
macOS CI runner that took ~35 s per server, longer than the local voice server's start wait, so its tests timed out.
The voice server, the app server and the other local servers (alice.localhttp) skip the lookup; these tests fail
if it comes back."""

from __future__ import annotations

import http.client
import importlib.util
import socket
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

import alice.voice.tts as tts
from alice.app.server import QuietHTTPServer
from alice.localhttp import LocalHTTPServer, LocalThreadingHTTPServer


@pytest.fixture
def no_reverse_dns(monkeypatch):
    def fail(*a, **kw):
        raise AssertionError("socket.getfqdn must not be called when a server starts")

    monkeypatch.setattr(socket, "getfqdn", fail)


def _tts_server_module():
    spec = importlib.util.spec_from_file_location("tts_server_bind", Path(tts.__file__).with_name("tts_server.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _serves(srv) -> int:
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        conn.request("GET", "/health")
        return conn.getresponse().status
    finally:
        srv.shutdown()
        srv.server_close()


def test_voice_server_starts_without_a_reverse_lookup(no_reverse_dns):
    mod = _tts_server_module()
    srv = mod.Server(("127.0.0.1", 0), mod.Handler)
    assert srv.server_name == "127.0.0.1" and srv.server_port == srv.server_address[1]
    assert _serves(srv) == 200


class Ok(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.mark.parametrize("cls", [QuietHTTPServer, LocalHTTPServer, LocalThreadingHTTPServer])
def test_local_servers_bind_without_a_reverse_lookup(no_reverse_dns, cls):
    srv = cls(("127.0.0.1", 0), Ok)
    assert srv.server_name == "127.0.0.1" and srv.server_port == srv.server_address[1]
    assert _serves(srv) == 204


def test_site_preview_serves_without_a_reverse_lookup(no_reverse_dns, tmp_path):
    from alice import site

    (tmp_path / "index.html").write_text("<h1>ok</h1>", encoding="utf-8")
    srv, url = site.serve(tmp_path)
    try:
        assert urllib.request.urlopen(url, timeout=5).read() == b"<h1>ok</h1>"
    finally:
        srv.shutdown()
        srv.server_close()
