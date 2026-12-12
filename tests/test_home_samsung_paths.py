"""Samsung TV remote: the paths test_home.py doesn't reach (REST errors, connection setup, closed sockets, app list)."""

from __future__ import annotations

import json
import ssl
import sys
import types

import httpx
import pytest

from alice.home import samsung


class FakeWS:
    """A sync websocket: each incoming item is a dict (sent as JSON), a raw string, or an exception to raise."""

    def __init__(self, incoming=(), send_error=None):
        self.incoming = list(incoming)
        self.sent: list[dict] = []
        self.timeouts: list[float] = []
        self.send_error = send_error
        self.closed = 0

    def recv(self, timeout=None):
        self.timeouts.append(timeout)
        if not self.incoming:
            raise TimeoutError
        item = self.incoming.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item if isinstance(item, str) else json.dumps(item)

    def send(self, data):
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(json.loads(data))

    def close(self):
        self.closed += 1


class ConnectionClosed(Exception):
    """Same name as websockets' class; samsung only checks the class name."""


class ConnectionClosedOK(ConnectionClosed):
    pass


def install_connect(monkeypatch, connect):
    mod = types.ModuleType("websockets.sync.client")
    mod.connect = connect
    monkeypatch.setitem(sys.modules, "websockets.sync.client", mod)


def connect_to(monkeypatch, ws):
    seen = {}

    def connect(url, **kw):
        seen.update(url=url, **kw)
        return ws

    install_connect(monkeypatch, connect)
    return seen


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(samsung.time, "sleep", lambda s: None)


CONNECT = {"event": "ms.channel.connect", "data": {}}


# --- REST -----------------------------------------------------------------------------------------------------------


def test_info_needs_a_host():
    with pytest.raises(samsung.TVError, match="no Samsung TV address"):
        samsung.info("")


class Resp:
    def __init__(self, data=None, status=200, bad_json=False):
        self.data, self.status, self.bad_json = data, status, bad_json

    def raise_for_status(self):
        if self.status >= 400:
            raise httpx.HTTPStatusError("bad", request=httpx.Request("GET", "http://x"), response=httpx.Response(500))

    def json(self):
        if self.bad_json:
            raise ValueError("not json")
        return self.data


def test_info_returns_the_device_dict(monkeypatch):
    calls = []
    monkeypatch.setattr(samsung.httpx, "get", lambda url, timeout: calls.append((url, timeout)) or Resp({"device": {}}))
    assert samsung.info("10.0.0.5", 2) == {"device": {}}
    assert calls == [("http://10.0.0.5:8001/api/v2/", 2)]


@pytest.mark.parametrize("make", [
    lambda: Resp(status=500),
    lambda: Resp(bad_json=True),
    lambda: (_ for _ in ()).throw(httpx.ConnectError("refused")),
    lambda: (_ for _ in ()).throw(httpx.InvalidURL("bad host")),
])
def test_info_unreachable(monkeypatch, make):
    monkeypatch.setattr(samsung.httpx, "get", lambda url, timeout: make())
    with pytest.raises(samsung.TVError, match="could not reach the TV"):
        samsung.info("10.0.0.5")


def test_info_that_is_not_a_dict(monkeypatch):
    monkeypatch.setattr(samsung.httpx, "get", lambda url, timeout: Resp(["not", "a", "tv"]))
    with pytest.raises(samsung.TVError, match="did not answer like a Samsung TV"):
        samsung.info("10.0.0.5")


def test_power_state_is_lower_case():
    assert samsung.power_state({"device": {"PowerState": "On"}}) == "on"
    assert samsung.power_state({}) == "on"


@pytest.mark.parametrize("data, want", [
    ({"device": {"type": "Samsung SmartTV"}}, True),
    ({"device": {"name": "[TV] SAMSUNG Q60"}}, True),
    ({"device": {"name": "Living room", "type": "LG"}}, False),
    ({}, False),
])
def test_is_samsung(data, want):
    assert samsung.is_samsung(data) is want


def test_text_message_is_base64():
    assert samsung.text_message("hi")["params"] == {"Cmd": "aGk=", "DataOfCmd": "base64",
                                                    "TypeOfRemote": "SendInputString"}


# --- find_app -------------------------------------------------------------------------------------------------------


def test_find_app_prefers_an_exact_name_over_a_partial_one():
    installed = [{"name": "Apple TV+", "appId": "a1"}, {"name": "Apple TV", "appId": "a2"}]
    assert samsung.find_app(" Apple TV ", installed) == "a2"


def test_find_app_partial_name_ignores_spaces_and_case():
    installed = [{"name": None, "appId": "x"}, {"name": "Prime Video", "appId": "p1"}]
    assert samsung.find_app("primevideo", installed) == "p1"
    assert samsung.find_app("PRIME", installed) == "p1"


def test_find_app_tizen_package_ids_pass_through():
    assert samsung.find_app("org.tizen.browser", []) == "org.tizen.browser"


def test_find_app_falls_back_to_the_known_table():
    assert samsung.find_app("Disney", [{"name": "Netflix", "appId": "n"}]) == samsung.APPS["disney"]


# --- Remote: connecting ---------------------------------------------------------------------------------------------


def test_remote_needs_a_host():
    with pytest.raises(samsung.TVError, match="no Samsung TV address"):
        samsung.Remote("")


def test_url_with_and_without_token():
    base = f"wss://tv:8002/api/v2/channels/samsung.remote.control?name={samsung.CLIENT_NAME}"
    assert samsung.Remote("tv").url() == base
    assert samsung.Remote("tv", "777").url() == base + "&token=777"


def test_missing_websockets_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "websockets.sync.client", None)
    with pytest.raises(samsung.TVError, match="websockets is not installed"):
        with samsung.Remote("tv"):
            pass


def test_connection_error_names_the_exception(monkeypatch):
    def connect(url, **kw):
        raise OSError("no route")

    install_connect(monkeypatch, connect)
    with pytest.raises(samsung.TVError, match=r"could not open .*\(tv\): OSError"):
        with samsung.Remote("tv"):
            pass


def test_connect_skips_the_certificate_check_and_keeps_an_old_token(monkeypatch):
    ws = FakeWS([CONNECT])
    seen = connect_to(monkeypatch, ws)
    with samsung.Remote("tv", "old") as r:
        assert r.ws is ws
    assert r.token == "old" and ws.closed == 1
    assert seen["url"].endswith("&token=old") and seen["open_timeout"] == 5 and seen["close_timeout"] == 2
    assert seen["ssl"].check_hostname is False and seen["ssl"].verify_mode == ssl.CERT_NONE


def test_with_a_token_the_wait_is_short(monkeypatch):
    ws = FakeWS([CONNECT])
    connect_to(monkeypatch, ws)
    with samsung.Remote("tv", "t", timeout=30):
        pass
    # deadline - monotonic() can come out as 8.000000000000028 when the clock hasn't moved (Windows' coarse clock)
    assert ws.timeouts[0] == pytest.approx(8, abs=0.5)


def test_other_messages_before_connect_are_skipped(monkeypatch):
    ws = FakeWS(["not json", {"event": "ms.channel.ready"}, {"event": "ms.channel.connect", "data": {"token": "9"}}])
    connect_to(monkeypatch, ws)
    with samsung.Remote("tv") as r:
        pass
    assert r.token == "9"


def test_permission_prompt_timing_out(monkeypatch):
    ws = FakeWS([{"event": "ms.channel.timeOut"}])
    connect_to(monkeypatch, ws)
    with pytest.raises(samsung.TVError, match="did not allow"):
        with samsung.Remote("tv"):
            pass
    assert ws.closed == 1


def test_no_answer_at_all(monkeypatch):
    ws = FakeWS([])
    connect_to(monkeypatch, ws)
    with pytest.raises(samsung.TVError, match="did not answer"):
        with samsung.Remote("tv"):
            pass
    assert ws.closed == 1


def test_deadline_passes_while_messages_keep_coming(monkeypatch):
    clock = [0.0]

    def monotonic():
        clock[0] += 5
        return clock[0]

    monkeypatch.setattr(samsung.time, "monotonic", monotonic)
    ws = FakeWS([{"event": "ms.channel.ready"}] * 10)
    connect_to(monkeypatch, ws)
    with pytest.raises(samsung.TVError, match="did not answer"):
        with samsung.Remote("tv", timeout=12):
            pass


def test_connection_closed_during_the_handshake(monkeypatch):
    connect_to(monkeypatch, FakeWS([ConnectionClosedOK("bye")]))
    with pytest.raises(samsung.TVError, match="closed the remote-control connection"):
        with samsung.Remote("tv"):
            pass


def test_other_receive_errors_are_not_hidden(monkeypatch):
    connect_to(monkeypatch, FakeWS([RuntimeError("boom")]))
    with pytest.raises(RuntimeError, match="boom"):
        with samsung.Remote("tv"):
            pass


def test_exit_without_a_connection_does_nothing():
    samsung.Remote("tv").__exit__(None, None, None)


def test_closed_check_looks_at_the_class_name():
    assert samsung._closed(ConnectionClosedOK())
    assert not samsung._closed(RuntimeError())


# --- Remote: commands -----------------------------------------------------------------------------------------------


def connected(monkeypatch, incoming=(), send_error=None):
    ws = FakeWS([CONNECT, *incoming], send_error=send_error)
    connect_to(monkeypatch, ws)
    return ws


def test_send_on_a_closed_connection(monkeypatch):
    connected(monkeypatch, send_error=ConnectionClosed("gone"))
    with samsung.Remote("tv") as r:
        with pytest.raises(samsung.TVError, match="closed the remote-control connection"):
            r.send({"x": 1})


def test_other_send_errors_are_not_hidden(monkeypatch):
    connected(monkeypatch, send_error=BrokenPipeError("pipe"))
    with samsung.Remote("tv") as r:
        with pytest.raises(BrokenPipeError):
            r.send({"x": 1})


def test_keys_are_clamped_and_paced(monkeypatch):
    pauses = []
    monkeypatch.setattr(samsung.time, "sleep", pauses.append)
    ws = connected(monkeypatch)
    with samsung.Remote("tv") as r:
        r.keys("KEY_UP", 500)
    assert len(ws.sent) == 50 and pauses.count(0.15) == 49 and pauses[-1] == 0.2
    ws.sent.clear()
    ws.incoming = [CONNECT]
    with samsung.Remote("tv") as r:
        r.keys("KEY_DOWN", 0)
    assert len(ws.sent) == 1


def test_installed_apps(monkeypatch):
    apps = [{"name": "Exxen", "appId": "e1"}]
    ws = connected(monkeypatch, [{"event": "other"}, {"event": "ed.installedApp.get", "data": {"data": apps}}])
    with samsung.Remote("tv") as r:
        assert r.installed_apps() == apps
    assert ws.sent == [samsung.APPS_REQUEST]


def test_installed_apps_with_an_empty_answer(monkeypatch):
    connected(monkeypatch, [{"event": "ed.installedApp.get", "data": None}])
    with samsung.Remote("tv") as r:
        assert r.installed_apps() == []


def test_installed_apps_when_the_tv_stays_quiet(monkeypatch):
    connected(monkeypatch)
    with samsung.Remote("tv") as r:
        assert r.installed_apps() == []


def test_installed_apps_gives_up_after_five_seconds(monkeypatch):
    connected(monkeypatch, [{"event": "other"}] * 3)
    with samsung.Remote("tv") as r:
        clock = [0.0]

        def monotonic():
            clock[0] += 2
            return clock[0]

        monkeypatch.setattr(samsung.time, "monotonic", monotonic)
        assert r.installed_apps() == []


def test_launch_sends_a_deep_link(monkeypatch):
    ws = connected(monkeypatch)
    with samsung.Remote("tv") as r:
        r.launch("111299001912", "v=abc")
    assert ws.sent == [samsung.launch_message("111299001912", "v=abc")]
