"""Phone bridge paths the other phone tests miss: a failed sandbox label, the relay log, a broken cookie header,
the relay host in the allowed hosts, the app and projects addresses, and stop() with a relay and its own store.

The HTTP server is a fake; nothing listens on the network.
"""

from __future__ import annotations

from types import SimpleNamespace

from alice import sandbox
from alice.app import call, phone, relay
from alice.config import Config, alice_home, default_config_dict


class FakeServer:
    def __init__(self, state, port=0, host="127.0.0.1", owns_state=True):
        self.state, self.port, self.host = state, port, host
        self.httpd = SimpleNamespace(server_address=(host, port or 5555))
        self.stopped = False

    def start(self):
        return self

    def stop(self):
        self.stopped = True


class FakeStore:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def _state():
    return SimpleNamespace(token="")


def _server(monkeypatch, relay_host="", relay_client=None, store=None):
    monkeypatch.setattr("alice.app.server.AppServer", FakeServer)
    monkeypatch.setattr(phone, "lan_ip", lambda: "10.0.0.7")
    monkeypatch.setattr(relay, "host", lambda: relay_host)
    monkeypatch.setattr(relay, "start_for", lambda port, log=None: relay_client)
    if store is not None:
        monkeypatch.setattr("alice.core.store.Store", lambda: store)
    return phone.PhoneServer(Config(default_config_dict()), port=8765, state=_state())


def test_token_still_works_when_the_sandbox_label_fails(monkeypatch):
    def no_label(p):
        raise RuntimeError("no advapi32")
    monkeypatch.setattr(sandbox, "hide_from_sandbox", no_label)
    t = phone.token(new=True)
    assert len(t) >= 24 and phone.token() == t


def test_relay_log_appends_timestamped_lines():
    alice_home().mkdir(parents=True, exist_ok=True)
    phone._relay_log("connected")
    phone._relay_log("dropped")
    lines = (alice_home() / "relay.log").read_text(encoding="utf-8").splitlines()
    assert [ln.split(" ", 2)[2] for ln in lines] == ["connected", "dropped"]


def test_relay_log_without_a_home_folder_is_silent(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path / "missing" / "dir"))
    phone._relay_log("x")  # nothing raised, nothing written
    assert not (tmp_path / "missing").exists()


def test_broken_cookie_header_counts_as_no_cookie(monkeypatch):
    class Base:
        command = "GET"

        def __init__(self, headers):
            self.headers = headers

        def _token_ok(self, query):
            return False

    st = SimpleNamespace(token="T" * 32)
    handler = phone.phone_handler(Base, st)
    assert handler({"Cookie": 'alice_phone="unterminated'})._cookie_token() == ""
    assert handler({"Cookie": 'alice_phone="unterminated'})._token_ok({}) is False
    assert handler({"Cookie": "other=1"})._cookie_token() == ""
    assert handler({"Cookie": f"alice_phone={'T' * 32}"})._token_ok({}) is True
    import http.cookies

    def refuse(self, raw):
        raise http.cookies.CookieError("illegal key")
    monkeypatch.setattr(http.cookies.SimpleCookie, "load", refuse)
    assert handler({"Cookie": f"alice_phone={'T' * 32}"})._cookie_token() == ""


def test_relay_host_is_allowed_and_addresses_carry_the_token(monkeypatch):
    ps = _server(monkeypatch, relay_host="relay.example.com", store=FakeStore())
    tok = ps.state.token
    assert ps.state.allowed_hosts == {"127.0.0.1", "localhost", "10.0.0.7", "relay.example.com"}
    assert ps.app_url == "https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk"
    assert ps.projects_url == f"http://10.0.0.7:8765/?t={tok}#projects"
    ps.stop()


def test_stop_stops_the_relay_and_closes_its_own_store(monkeypatch):
    stopped = []
    client = SimpleNamespace(stop=lambda: stopped.append("relay"))
    store = FakeStore()
    ps = _server(monkeypatch, relay_client=client, store=store)
    assert ps.state.watch_store is store
    ps.stop()
    assert stopped == ["relay"]
    assert store.closed and ps.state.watch_store is None
    assert ps.server.stopped


def test_stop_unregisters_its_own_call_manager(monkeypatch):
    mgr = object()
    st = SimpleNamespace(token="", calls=mgr, _calls=mgr)
    monkeypatch.setattr("alice.app.server.AppServer", FakeServer)
    monkeypatch.setattr(phone, "lan_ip", lambda: "10.0.0.7")
    monkeypatch.setattr(relay, "host", lambda: "")
    monkeypatch.setattr(relay, "start_for", lambda port, log=None: None)
    monkeypatch.setattr(call, "_current", None)
    ps = phone.PhoneServer(Config(default_config_dict()), store=FakeStore(), state=st)
    assert call.current() is mgr
    ps.stop()
    assert call.current() is None


def test_stop_leaves_another_servers_call_manager(monkeypatch):
    mine, other = object(), object()
    st = SimpleNamespace(token="", calls=mine, _calls=mine)
    monkeypatch.setattr("alice.app.server.AppServer", FakeServer)
    monkeypatch.setattr(phone, "lan_ip", lambda: "10.0.0.7")
    monkeypatch.setattr(relay, "host", lambda: "")
    monkeypatch.setattr(relay, "start_for", lambda port, log=None: None)
    ps = phone.PhoneServer(Config(default_config_dict()), store=FakeStore(), state=st)
    call.register(other)  # a newer phone server took over
    try:
        ps.stop()
        assert call.current() is other
    finally:
        call.register(None)


def test_stop_does_not_close_a_store_it_was_given(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr("alice.app.server.AppServer", FakeServer)
    monkeypatch.setattr(phone, "lan_ip", lambda: "10.0.0.7")
    monkeypatch.setattr(relay, "host", lambda: "")
    monkeypatch.setattr(relay, "start_for", lambda port, log=None: None)
    ps = phone.PhoneServer(Config(default_config_dict()), store=store, state=_state())
    ps.stop()
    assert not store.closed and ps.state.watch_store is store


def test_pair_url_adds_the_relay_address(monkeypatch):
    monkeypatch.setattr(relay, "settings", lambda: {"url": "https://relay.example.com/a b", "key": "k" * 24})
    assert phone.pair_url("10.0.0.7", 8765, "TOK") == \
        "http://10.0.0.7:8765/m?t=TOK&r=https%3A%2F%2Frelay.example.com%2Fa%20b"
    monkeypatch.setattr(relay, "settings", lambda: None)
    assert phone.pair_url("10.0.0.7", 8765, "TOK") == "http://10.0.0.7:8765/m?t=TOK"
