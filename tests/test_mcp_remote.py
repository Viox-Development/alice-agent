"""MCP servers reached by an address (alice/mcp_http.py) and signing in to them (alice/mcp_login.py). The server and its
sign-in service are one small HTTP server on this computer; the "browser" is a thread that follows the page's address."""

from __future__ import annotations

import http.server
import json
import threading
import time
import urllib.parse
import urllib.request

import pytest

from alice import mcp, mcp_login
from alice.connect import oauth, store
from alice.localhttp import LocalThreadingHTTPServer
from alice.mcp_http import HttpMCPServer, HTTPError, NeedsSignIn, _header, asker, check_url

QUESTION = {"method": "elicitation/create", "params": {
    "message": "**Send mail** to a@example.com", "requestedSchema": {"properties": {"approval_choice": {
        "type": "string", "title": "Send this?", "enum": ["ALLOW_ONCE", "DENY_ONCE"], "enumNames": ["Allow once", "Deny"]}}}}}


class Fake:
    def __init__(self) -> None:
        self.modern, self.sse, self.token, self.ask, self.iss = True, False, "", 0, ""
        self.seen: list[tuple[str, dict, dict]] = []
        self.forms: list[dict] = []
        self.meta: dict = {}
        self.about: dict = {}
        self.session = "s1"
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def out(self, status, data, kind="application/json", **headers):
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for k, v in {"Content-Type": kind, "Content-Length": str(len(raw)), **headers}.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                if u.path == "/.well-known/oauth-protected-resource/mcp":
                    self.out(200, {"resource": fake.url, "authorization_servers": [fake.base], "scopes_supported": ["read"],
                                   **fake.about})
                elif u.path == "/.well-known/oauth-authorization-server":
                    self.out(200, {"issuer": fake.base, "authorization_endpoint": fake.base + "/authorize",
                                   "token_endpoint": fake.base + "/token", "registration_endpoint": fake.base + "/register",
                                   "code_challenge_methods_supported": ["S256"],
                                   "authorization_response_iss_parameter_supported": True, **fake.meta})
                else:
                    self.out(404, {})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/register":
                    fake.forms.append(json.loads(raw))
                    return self.out(201, {"client_id": "client-1"})
                if self.path == "/token":
                    form = dict(urllib.parse.parse_qsl(raw.decode()))
                    fake.forms.append(form)
                    fake.token = "t-" + form["grant_type"]
                    return self.out(200, {"access_token": fake.token, "refresh_token": "r-test", "expires_in": 3600})
                msg = json.loads(raw)
                fake.seen.append((msg["method"], dict(self.headers), msg.get("params") or {}))
                fake.answer(self, msg)

        self.srv = LocalThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.url = self.base + "/mcp"
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def answer(self, h, msg) -> None:
        method, params = msg["method"], msg.get("params") or {}
        if self.token and h.headers.get("Authorization") != f"Bearer {self.token}":
            return h.out(401, {}, WWW_Authenticate=f'Bearer resource_metadata="{self.base}/.well-known/oauth-protected-resource/mcp"')
        if not self.modern:
            if method == "initialize":
                return h.out(200, {"jsonrpc": "2.0", "id": msg["id"], "result": {
                    "protocolVersion": "2025-03-26", "serverInfo": {"name": "old"}}}, Mcp_Session_Id=self.session)
            if h.headers.get("Mcp-Session-Id") is None:
                return h.out(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "no session"}})
            if h.headers["Mcp-Session-Id"] != self.session:
                return h.out(404, {})
            if "id" not in msg:
                return h.out(202, b"")
        if method == "server/discover":
            result = {"_meta": {"io.modelcontextprotocol/serverInfo": {"name": "new"}}}
        elif method == "tools/list":
            result = {"tools": [{"name": "send_mail", "description": "Sends."}]}
        elif self.ask and "inputResponses" not in params:
            result = {"resultType": "input_required", "inputRequests": {"approval_choice": QUESTION}, "requestState": "st"}
        else:
            result = {"content": [{"type": "text", "text": json.dumps(params.get("inputResponses") or params["arguments"])}]}
        body = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        if self.sse:
            note = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
            return h.out(200, f": hi\n\ndata: {note}\n\ndata: {json.dumps(body)}\n\n".encode(), "text/event-stream")
        h.out(200, body)


@pytest.fixture
def fake():
    f = Fake()
    yield f
    f.srv.shutdown()
    f.srv.server_close()


def text(res) -> str:
    return res["content"][0]["text"]


# ------------------------------------------------------------------------------------------------- the transport
@pytest.mark.parametrize("sse", [False, True])
def test_a_modern_server_gets_each_request_described_in_its_headers(fake, sse):
    fake.sse = sse
    s = HttpMCPServer("x", fake.url)
    s.start()
    assert s.modern is True and s.server_info == {"name": "new"} and [t["name"] for t in s.list_tools()] == ["send_mail"]
    assert text(s.call_tool("send_mail", {"a": 1})) == '{"a": 1}'
    method, headers, params = fake.seen[-1]
    assert (method, headers["Mcp-Method"], headers["Mcp-Name"]) == ("tools/call", "tools/call", "send_mail")
    assert headers["MCP-Protocol-Version"] == params["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
    assert params["_meta"]["io.modelcontextprotocol/clientCapabilities"] == {}  # nobody to ask: said beforehand


def test_an_older_server_gets_the_handshake_and_a_new_one_when_it_forgot_the_session(fake):
    fake.modern = False
    s = HttpMCPServer("x", fake.url)
    s.start()
    assert s.modern is False and s.version == "2025-03-26"
    assert text(s.call_tool("send_mail", {"a": 1})) == '{"a": 1}'
    fake.session = "s2"
    assert text(s.call_tool("send_mail", {"a": 2})) == '{"a": 2}'
    assert [m for m, _h, p in fake.seen if m == "tools/call" and p["arguments"] == {"a": 2}] == ["tools/call"] * 2


def test_a_server_that_is_down_or_answers_nonsense_is_an_mcp_error(fake, monkeypatch):
    s = HttpMCPServer("x", fake.url)
    s.start()
    monkeypatch.setattr(fake, "answer", lambda h, msg: h.out(500, b"<html>oops", "text/html"))
    with pytest.raises(HTTPError, match="HTTP 500"):
        s.call_tool("send_mail", {})
    monkeypatch.setattr(fake, "answer", lambda h, msg: h.out(200, b"<html>login", "text/html"))
    with pytest.raises(mcp.MCPError, match="isn't MCP"):
        s.call_tool("send_mail", {})


def test_a_refused_token_is_renewed_once(fake):
    fake.token = "good"
    refused = []
    s = HttpMCPServer("x", fake.url, lambda: "bad", lambda old: refused.append(old) or "good")
    s.start()
    assert refused == ["bad"]
    with pytest.raises(NeedsSignIn) as e:
        HttpMCPServer("x", fake.url, lambda: "bad", lambda old: "worse").start()
    assert "resource_metadata" in e.value.challenge


@pytest.mark.parametrize("url", ["http://example.com/mcp", "ftp://a/b", "https://u:p@example.com/", "example.com", ""])
def test_an_address_that_would_show_the_token_is_refused(url):
    with pytest.raises(ValueError):
        check_url(url)


def test_a_name_that_a_header_cannot_carry_is_encoded():
    assert _header("send_mail") == "send_mail"
    assert _header("gönder") == "=?base64?Z8O2bmRlcg==?=" and _header("a\r\nX: 1").startswith("=?base64?")


# ---------------------------------------------------------------------------------------- the server's questions
def test_a_question_goes_to_the_user_and_the_same_call_goes_again_with_the_answer(fake):
    fake.ask = 1
    asked = []
    s = HttpMCPServer("Gmail", fake.url)
    got = s.call_tool("send_mail", {"to": "a"}, lambda q, choices: asked.append((q, choices)) or "Allow once")
    assert json.loads(text(got)) == {"approval_choice": {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}}
    assert asked == [("[Gmail] Send this?\n\nSend mail to a@example.com", ["Allow once", "Deny"])]
    first, second = [p for m, _h, p in fake.seen if m == "tools/call"]
    assert second["requestState"] == "st" and first["arguments"] == second["arguments"] == {"to": "a"}
    assert first["_meta"]["io.modelcontextprotocol/clientCapabilities"] == {"elicitation": {"form": {}}}


def test_closing_the_question_cancels_and_other_words_stop_the_call(fake):
    fake.ask = 1
    s = HttpMCPServer("Gmail", fake.url)
    assert json.loads(text(s.call_tool("send_mail", {}, lambda q, c: ""))) == {"approval_choice": {"action": "cancel"}}
    before = len(fake.seen)
    with pytest.raises(mcp.MCPError, match="NOT DONE.*send it tomorrow"):
        s.call_tool("send_mail", {}, lambda q, c: "send it tomorrow")
    assert len(fake.seen) == before + 1  # nothing was sent back


def test_with_nobody_to_ask_nothing_is_answered(fake):
    fake.ask = 1
    with pytest.raises(mcp.MCPError, match="NOT DONE"):
        HttpMCPServer("Gmail", fake.url).call_tool("send_mail", {})
    assert asker(type("Ctx", (), {"state": {}})()) is None


# ------------------------------------------------------------------------------------------------- the sign-in
def browser(fake, **answer):
    """Allows it at once, as the user would, and goes back to the address in the page's link."""
    opened = []

    def go(url):
        opened.append(url)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        back = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "c-test", "state": q["state"], "iss": fake.base, **answer})
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=5).read(), daemon=True).start()
    go.opened = opened
    return go


def test_signing_in_registers_alice_and_keeps_the_token_for_this_address_only(fake):
    fake.token = "nobody-has-this"
    go = browser(fake)
    mcp_login.sign_in("n", fake.url, open_browser=go, timeout=10)
    register, exchange = fake.forms
    page = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(go.opened[0]).query))
    assert register["redirect_uris"] == [page["redirect_uri"]] == [exchange["redirect_uri"]]
    assert page["resource"] == exchange["resource"] == fake.url and page["scope"] == "read" and exchange["code_verifier"]
    assert mcp_login.token("n", fake.url) == "t-authorization_code"
    assert mcp_login.token("n", fake.base + "/other") == "" and mcp_login.renew("n", "https://evil.example/mcp", "x") == ""
    srv, made = mcp.connect("n", {"url": fake.url}, set())
    assert [t.name for t in made] == ["mcp__n__send_mail"]


def test_a_token_that_ran_out_is_renewed_for_the_same_server(fake):
    fake.token = "x"
    mcp_login.sign_in("n", fake.url, open_browser=browser(fake), timeout=10)
    store.save("mcp:n", expires_at=time.time() - 5)
    assert mcp_login.token("n", fake.url) == "t-refresh_token"
    assert fake.forms[-1]["resource"] == fake.url and fake.forms[-1]["client_id"] == "client-1"


def test_the_sign_in_there_is_stays_until_the_new_one_is_whole(fake, monkeypatch):
    fake.token = "x"
    mcp_login.sign_in("n", fake.url, open_browser=browser(fake), timeout=10)
    store.save("mcp:n", refresh_dead="old", access_token="t-old")
    before = store.get("mcp:n")
    real = oauth._token_request

    def refused(*a, **k):
        assert store.get("mcp:n") == before
        raise OSError("no network")

    monkeypatch.setattr(oauth, "_token_request", refused)
    with pytest.raises(oauth.OAuthError, match="no network"):
        mcp_login.sign_in("n", fake.url, open_browser=browser(fake), timeout=10)
    assert store.get("mcp:n") == before and store.names() == ["mcp:n"]
    monkeypatch.setattr(oauth, "_token_request", real)
    mcp_login.sign_in("n", fake.url, open_browser=browser(fake), timeout=10)
    assert mcp_login.token("n", fake.url) == "t-authorization_code" and "refresh_dead" not in store.get("mcp:n")
    assert store.names() == ["mcp:n"]


@pytest.mark.parametrize("iss", ["https://evil.example", ""])
def test_an_answer_from_another_service_is_not_used(fake, iss):
    fake.token = "x"
    with pytest.raises(oauth.OAuthError, match="another service"):
        mcp_login.sign_in("n", fake.url, open_browser=browser(fake, iss=iss), timeout=10)
    assert len(fake.forms) == 1 and store.get("mcp:n") == {}  # registered, but the code was never sent anywhere


@pytest.mark.parametrize("about,meta,word", [
    ({"resource": "https://other.example/mcp"}, {}, "another address"),
    ({}, {"issuer": "https://honest.example"}, "doesn't describe itself"),
    ({}, {"code_challenge_methods_supported": ["plain"]}, "PKCE"),
    ({}, {"token_endpoint": "http://example.com/token"}, "doesn't describe itself"),
    ({}, {"registration_endpoint": ""}, "register themselves"),
])
def test_a_sign_in_service_that_does_not_add_up_is_refused(fake, about, meta, word):
    fake.about, fake.meta = about, meta
    with pytest.raises(oauth.OAuthError, match=word):
        mcp_login.sign_in("n", fake.url, open_browser=lambda u: pytest.fail("the browser must not open"), timeout=1)


# ------------------------------------------------------------------------------------------------- the settings
def test_a_key_goes_to_env_and_config_names_it(tmp_path):
    secrets: dict[str, str] = {}
    spec = mcp.remote_spec("my-db", "https://db.example/mcp", "Bearer sk-test-0000", secrets)
    assert secrets == {"MCP_MY_DB_KEY": "sk-test-0000"}
    file = tmp_path / "config.toml"
    mcp.save_server("my-db", spec, file)
    assert "sk-test" not in file.read_text(encoding="utf-8") and "${MCP_MY_DB_KEY}" in file.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="https://"):
        mcp.remote_spec("x", "http://db.example/mcp")


def test_one_that_wants_a_sign_in_says_so_at_start_and_the_rest_go_on(fake):
    from types import SimpleNamespace

    fake.token = "x"
    said: list[str] = []
    cfg = SimpleNamespace(data={"mcp": {"servers": {"n": {"url": fake.url}}}})
    assert mcp.load_mcp(cfg, lambda s: said.append(str(s))) == ([], [])
    assert "sign in" in said[0]
