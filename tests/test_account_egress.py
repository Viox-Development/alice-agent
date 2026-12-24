"""alice/account/egress.py: what an account's core on the server may connect to (#1284)."""

from __future__ import annotations

import http.server
import socket
import threading

import httpx
import pytest

from alice import cloud
from alice.account import cloud_chat, egress

PUBLIC = "1.1.1.1"


@pytest.fixture
def local():
    """A service on this machine's loopback, with what was asked of it."""
    asked: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_address[1], asked
    finally:
        srv.shutdown()
        srv.server_close()


def _names(monkeypatch, answers: dict[str, list[str]]):
    """A name server: each name gives its answers one after another, the last one from then on."""
    def lookup(host, port, *a, **k):
        name = host.decode() if isinstance(host, bytes) else host
        left = answers.get(name)
        ip = name if left is None else left.pop(0) if len(left) > 1 else left[0]
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)


def test_the_address_that_was_checked_is_the_one_connected_to(monkeypatch, local):
    port, asked = local
    _names(monkeypatch, {"models.example": [PUBLIC, "127.0.0.1"]})
    assert cloud_chat.provider_allowed(f"http://models.example:{port}/v1", set())
    with egress.guarded(set), pytest.raises(httpx.ConnectError):
        httpx.get(f"http://models.example:{port}/v1/models", timeout=5, trust_env=False)
    assert asked == []


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::ffff:127.0.0.1]"])
def test_loopback_is_open_only_for_the_accounts_own_proxy(monkeypatch, local, host):
    port, asked = local
    _names(monkeypatch, {"localhost": ["127.0.0.1"], "::ffff:127.0.0.1": ["127.0.0.1"]})
    url = f"http://{host}:{port}/v1/models"
    with egress.guarded(set), pytest.raises(httpx.ConnectError):
        httpx.get(url, timeout=5, trust_env=False)
    assert asked == []
    with egress.guarded(lambda: {port}):
        assert httpx.get(url, timeout=5, trust_env=False).text == "ok"


def test_what_may_be_connected_to():
    assert egress.may_connect(PUBLIC, 443, set()) and egress.may_connect("2606:4700:4700::1111", 443, set())
    for ip in ("10.0.0.146", "192.168.1.1", "172.16.0.1", "100.64.0.1", "169.254.169.254", "0.0.0.0", "224.0.0.1", "::", "fe80::1%2",
               "fd00::1", "::ffff:10.0.0.1", "not an address"):
        assert not egress.may_connect(ip, 443, {443}), ip
    for ip in ("127.0.0.1", "127.8.8.8", "::1", "::ffff:127.0.0.1"):
        assert not egress.may_connect(ip, 8445, {8317}) and egress.may_connect(ip, 8317, {8317}), ip


def test_public_answers_stay_and_the_others_are_dropped(monkeypatch):
    def lookup(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0)) for ip in ("10.0.0.1", PUBLIC, "127.0.0.1")]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    before = socket.getaddrinfo
    with egress.guarded(set):
        assert [i[4][0] for i in socket.getaddrinfo("mixed.example", 443)] == [PUBLIC]
        assert len(socket.getaddrinfo("mixed.example", None)) == 3  # only a look, as provider_allowed makes one
        assert len(socket.getaddrinfo(None, 8000)) == 3             # an address to listen on
    assert socket.getaddrinfo is before


def test_an_accounts_core_runs_guarded(monkeypatch, tmp_path):
    """The proxy's port is read when it is needed: the proxy starts after the core and may move to another port."""
    real, seen = socket.getaddrinfo, []
    monkeypatch.setattr(cloud, "check_account_env", lambda account: None)
    monkeypatch.setattr(cloud, "alice_home", lambda: tmp_path)

    def core(account, once):
        for port in (40123, 40124):
            (tmp_path / "cliproxy").mkdir(exist_ok=True)
            (tmp_path / "cliproxy" / "config.yaml").write_text(f'host: "127.0.0.1"\nport: {port}\n', encoding="utf-8")
            seen.append(bool(socket.getaddrinfo("127.0.0.1", port)))
            with pytest.raises(socket.gaierror):
                socket.getaddrinfo("127.0.0.1", 8445)
        return 0

    monkeypatch.setattr(cloud, "_run_account", core)
    assert cloud.run_account("ayse") == 0 and seen == [True, True]
    assert socket.getaddrinfo is real
