"""The connection of the next request, opened while the user still talks (#1600)."""

from __future__ import annotations

import datetime
import json
import socket
import ssl
import threading
import time
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from alice.config import ProviderConfig
from alice.providers import jev_route, spare
from alice.providers.keypool import KeyPool
from alice.providers.openai_compat import OpenAICompatProvider
from alice.providers.router import Router
from alice.telemetry import request
from tests.conftest import FakeProvider, make_config

ANSWER = json.dumps({"choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
                     "model": "m", "usage": {}}).encode()


class Server:
    """A small HTTP/1.1 server that counts connections and what arrives on them."""

    def __init__(self, context: ssl.SSLContext | None = None, drop: bool = False):
        self.context, self.drop = context, drop
        self.opened = 0  # counted where connections arrive, one after the other
        self.dropped = threading.Event()
        self.requests: list[bytes] = []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _addr = self.sock.accept()
            except OSError:
                return
            self.opened += 1
            threading.Thread(target=self._serve, args=(conn, self.opened), daemon=True).start()

    def _serve(self, conn: socket.socket, nth: int) -> None:
        try:
            if self.context is not None:
                conn = self.context.wrap_socket(conn, server_side=True)
            if self.drop and nth == 1:
                conn.close()
                self.dropped.set()
                return
            data = b""
            while True:
                piece = conn.recv(65536)
                if not piece:
                    return
                data += piece
                head, sep, body = data.partition(b"\r\n\r\n")
                size = next((int(h.split(b":")[1]) for h in head.split(b"\r\n") if h.lower().startswith(b"content-length")), 0)
                if sep and len(body) >= size:
                    self.requests.append(data)
                    data = b""
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                                 + str(len(ANSWER)).encode() + b"\r\n\r\n" + ANSWER)
        except OSError:
            pass


@pytest.fixture
def tls(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
    pem = tmp_path / "server.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    trust = ssl.create_default_context(cafile=str(pem))
    return context, trust


@pytest.fixture(autouse=True)
def test_servers_are_not_this_computer(monkeypatch):
    monkeypatch.setattr(spare, "_is_local", lambda host: False)
    # The product gives an early line 5 s and then does without it. These tests are about the line, not its speed, and a
    # loaded Windows runner has taken longer than that for a handshake with this very computer.
    monkeypatch.setattr(spare, "CONNECT", 30.0)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)


def _provider(url: str, client: httpx.Client | None = None, name: str = "p") -> OpenAICompatProvider:
    return OpenAICompatProvider(ProviderConfig(name=name, base_url=url), client=client)


def _wait(check) -> bool:
    end = time.monotonic() + 5
    while time.monotonic() < end and not check():
        time.sleep(0.01)
    return bool(check())


def test_the_request_starts_on_the_line_opened_ahead(tls):
    context, trust = tls
    srv = Server(context)
    p = _provider(f"https://localhost:{srv.port}", httpx.Client(verify=trust))
    assert p.warm_up() and _wait(lambda: srv.opened == 1)
    assert srv.requests == [] and p.warmed_at == 0.0  # a handshake, and nothing else
    time.sleep(0.05)  # the server's TLS tickets are there by now: that is not a closed line
    before = time.monotonic()
    assert p.chat("m", [{"role": "user", "content": "x"}]).text == "hi"
    assert srv.opened == 1 and len(srv.requests) == 1 and p.warmed_at >= before
    p.chat("m", [{"role": "user", "content": "x"}])
    assert srv.opened == 1  # kept open by httpx, as any other
    p.close()


def test_a_plain_http_server_too():
    srv = Server()
    p = _provider(f"http://localhost:{srv.port}")
    assert p.warm_up() and _wait(lambda: srv.opened == 1)
    assert p.chat("m", [{"role": "user", "content": "x"}]).text == "hi" and srv.opened == 1


def test_a_line_the_server_closed_is_not_used(tls):
    context, trust = tls
    srv = Server(context, drop=True)
    p = _provider(f"https://localhost:{srv.port}", httpx.Client(verify=trust))
    assert p.warm_up() and srv.dropped.wait(5)
    time.sleep(0.1)
    assert p.chat("m", [{"role": "user", "content": "x"}]).text == "hi"
    assert srv.opened == 2 and p.warmed_at == 0.0


def test_an_old_line_is_replaced_and_a_forgotten_one_closed(monkeypatch):
    srv = Server()
    p = _provider(f"http://localhost:{srv.port}")
    p.warm_up()
    p.warm_up()
    assert _wait(lambda: srv.opened == 1)
    monkeypatch.setattr(spare, "RENEW", 0.0)
    monkeypatch.setattr(spare, "KEEP", 0.05)
    p.warm_up()
    assert _wait(lambda: srv.opened == 2) and _wait(lambda: p._spare._line is None)
    assert p.chat("m", [{"role": "user", "content": "x"}]).text == "hi" and srv.opened == 3


def test_other_tls_settings_get_a_line_of_their_own(tls):
    context, trust = tls
    srv = Server(context)
    client = httpx.Client(verify=trust)
    p = _provider(f"https://localhost:{srv.port}", client)
    p.warm_up()
    stream = p._spare.connect_tcp("localhost", srv.port, timeout=5, socket_options=[])
    other = stream.start_tls(trust_copy(trust), server_hostname="localhost", timeout=5)
    assert _wait(lambda: srv.opened == 2)
    other.close()


def trust_copy(context: ssl.SSLContext) -> ssl.SSLContext:
    new = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    new.check_hostname, new.verify_mode = False, ssl.CERT_NONE
    return new


def test_a_server_that_is_down_changes_nothing():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    p = _provider(f"http://localhost:{port}")
    with pytest.raises(httpcore.ConnectError):
        p.warm_up()
    srv = Server()
    p.cfg.base_url = f"http://localhost:{srv.port}"
    assert p.chat("m", [{"role": "user", "content": "x"}]).text == "hi"


def test_not_through_a_proxy_and_not_with_a_transport_of_its_own(monkeypatch):
    p = _provider("https://example.test", httpx.Client(proxy="http://127.0.0.1:9"))
    assert p.warm_up() is False
    p = _provider("https://example.test", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))))
    assert p.warm_up() is False


@pytest.mark.parametrize("host,local", [("localhost", True), ("127.0.0.1", True), ("::1", True), ("api.groq.com", False),
                                        ("192.168.1.5", False)])
def test_this_computers_own_servers_are_left_alone(host, local, monkeypatch):
    monkeypatch.undo()
    assert spare._is_local(host) is local


# ---------------------------------------------------------------------------------------------------- which model
class Warm(FakeProvider):
    def __init__(self, name):
        super().__init__(name, [])
        self.warmed_for: list[str] = []
        self.warmed_at = 0.0

    def warm_up(self, model=""):
        self.warmed_for.append(model)
        return True


def test_a_resting_model_is_passed_over():
    made = {n: Warm(n) for n in "ab"}
    r = Router(make_config({"brain": ["a:m", "b:n"]}), provider_factory=lambda pc: made[pc.name])
    assert r.warm_up(["a:m", "b:n"]) == "a:m"
    r.cooldown_until["a:m"] = time.monotonic() + 60
    assert r.warm_up(["a:m", "b:n"]) == "b:n" and made["b"].warmed_for == ["n"]
    r.cooldown_until["b:n"] = time.monotonic() + 60
    assert r.warm_up(["a:m", "b:n"]) == ""
    assert made["a"].calls == [] and made["b"].calls == []
    assert not r.warmed("a", 1.0)
    made["a"].warmed_at = 5.0
    assert r.warmed("a", 4.0) and not r.warmed("a", 6.0) and not r.warmed("zz", 1.0)


def test_a_pool_warms_the_key_whose_turn_is_next(tmp_path, monkeypatch):
    monkeypatch.setenv("POOL_KEY", "sk-test-0001")
    monkeypatch.setenv("POOL_KEY_2", "sk-test-0002")
    pc = ProviderConfig(name="p", base_url="http://p", api_key_env="POOL_KEY")
    made = []
    pool = KeyPool(pc, lambda c: made.append(Warm(c.api_key)) or made[-1], path=tmp_path / "k.json")
    turn = pool._next
    assert pool.warm_up("m") and pool._next == turn
    assert [len(w.warmed_for) for w in made] == [1, 0]
    made[1].warmed_at = 3.0
    assert pool.warmed_at == 3.0


def test_the_agent_warms_what_the_request_will_ask(workdir, monkeypatch):
    from alice.app.server import AppState

    c = make_config({"brain": ["a:m"], "fast": ["b:n"]})
    c.data["routing"] = {"enabled": True}
    made = {n: Warm(n) for n in "ab"}
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: made[pc.name])
    jev = []
    monkeypatch.setattr(jev_route, "warm_up", lambda config: jev.append(1))
    agent = state.live_chat().agent
    agent.warm_up()
    assert _wait(lambda: made["a"].warmed_for and made["b"].warmed_for and jev)
    c.data["routing"] = {"enabled": False}
    made["b"].warmed_for.clear()
    agent.warm_up()
    assert _wait(lambda: len(made["a"].warmed_for) == 2)
    time.sleep(0.05)
    assert made["b"].warmed_for == [] and len(jev) == 1


def test_the_proxy_on_this_computer_is_started_when_its_model_is_next(workdir, monkeypatch):
    from alice.app import cliproxy
    from alice.app.server import AppState

    c = make_config({"brain": ["cliproxy:m"]}, {"cliproxy": {"base_url": "http://127.0.0.1:1/v1", "api_key_env": ""},
                                                "a": {"base_url": "http://a", "api_key_env": ""}})
    c.data["routing"] = {"enabled": False}
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: Warm(pc.name))
    started = []
    monkeypatch.setattr(cliproxy, "ensure_started", lambda: started.append(1))
    agent = state.live_chat().agent
    agent.warm_up()
    assert _wait(lambda: started == [1])
    c.data["cliproxy"] = {"auto_start": False}
    agent.warm_up()
    c.data["cliproxy"] = {}
    c.data["roles"]["brain"] = ["a:m"]
    agent.warm_up()
    time.sleep(0.05)
    assert started == [1]


def test_the_record_says_the_connection_was_ready():
    from alice.agent import Agent

    clock = request.RequestClock()
    res = SimpleNamespace(provider="a", model="m")
    agent = SimpleNamespace(ctx=SimpleNamespace(state={request.STATE_KEY: clock}), is_child=False,
                            router=SimpleNamespace(warmed=lambda p, since: since == 1.0))
    Agent._time_call(agent, res, 1.0, 0.0)
    Agent._time_call(agent, res, 1.0, 0.0)
    row = clock.finish()
    assert row["warm"] == 1 and row["calls"] == 2


def test_jev_is_warmed_only_with_a_key(monkeypatch):
    monkeypatch.setattr(jev_route, "_engine", None)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    assert jev_route.warm_up(make_config({"brain": ["a:m"]})) is False
