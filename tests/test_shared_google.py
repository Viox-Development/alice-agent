"""ALICE's own Google client: the account server adds the secret (alice/account/google_tools.py), the computer does the rest
(alice/connect/shared_google.py). No secret may reach the computer, and no token may stay on the server."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import httpx
import pytest

from alice import hosts
from alice.account import google_tools, settings
from alice.account.google_tools import GoogleTools
from alice.connect import oauth, shared_google, store
from alice.tools import gmail
from alice.tools.base import ToolError
from tests.test_account_api import Client, Server, fast_argon  # noqa: F401

CID = "123-abc.apps.googleusercontent.com"
SECRET = "sk-test-0000"
VERIFIER = "v" * 64
CODE = {"grant_type": "authorization_code", "code": "4/abc", "redirect_uri": "http://127.0.0.1:50123/callback", "code_verifier": VERIFIER}
TOKENS = {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3599, "scope": "s", "token_type": "Bearer"}


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    s.api.settings = settings.Settings(google_tools=settings.GoogleTools(CID, SECRET, ("google_calendar", "gmail")))
    s.asked, s.answer = [], (200, {**TOKENS, "id_token": "who-they-are"})
    s.api.google_tools = GoogleTools(s.api, lambda f: (s.asked.append(f), s.answer)[1])
    yield s


def ask(server, data, address="1.2.3.4"):
    c = Client(server)
    c.address = address
    return c.call("POST", google_tools.PATH, data, auth=False, sign=False)


@pytest.fixture
def here(server, monkeypatch):
    """A computer whose HTTP reaches that server."""
    monkeypatch.setattr(shared_google, "_known", (0.0, {}))
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    sent = []

    def call(method, url, data=None):
        path = url.removeprefix(shared_google._server())
        assert path != url, f"went to {url}"
        sent.append((path, data))
        status, body = Client(server).call(method, path, data, auth=False, sign=False)
        return httpx.Response(status, json=body)

    monkeypatch.setattr(httpx, "get", lambda url, **k: call("GET", url))
    monkeypatch.setattr(httpx, "post", lambda url, json=None, **k: call("POST", url, json))
    monkeypatch.setattr(oauth, "_sleep", lambda s: None)
    return sent


# ------------------------------------------------------------------------------------------- the server
def test_the_server_adds_its_secret_and_hands_on_only_the_tokens(server):
    assert ask(server, {**CODE, "client_secret": "mine", "scope": "all"}) == (200, TOKENS)
    assert server.asked == [{**CODE, "client_id": CID, "client_secret": SECRET}]
    assert ask(server, {"grant_type": "refresh_token", "refresh_token": "rt-1"})[0] == 200
    assert server.asked[1] == {"grant_type": "refresh_token", "refresh_token": "rt-1", "client_id": CID, "client_secret": SECRET}


@pytest.mark.parametrize("change", [
    {"redirect_uri": "https://evil.example/callback"}, {"redirect_uri": "http://127.0.0.1:1/callback/../x"},
    {"redirect_uri": "http://127.0.0.1.evil.example:80/callback"}, {"redirect_uri": "http://127.0.0.1:80/callback\n"},
    {"code_verifier": "short"}, {"code_verifier": ""}, {"code": ""}, {"code": ["a"]}, {"code": "x" * 3000},
    {"grant_type": "client_credentials"}, {"grant_type": "refresh_token"},
])
def test_nothing_else_is_asked_with_the_secret(server, change):
    assert ask(server, {**CODE, **change}) == (400, {"error": "Bad request."})
    assert not server.asked


def test_googles_no_is_handed_on_and_a_broken_client_is_the_owners_trouble(server, capsys):
    server.answer = (400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
    assert ask(server, CODE) == server.answer
    server.answer = (401, {"error": "invalid_client", "error_description": f"{SECRET} is wrong"})
    status, body = ask(server, CODE)
    assert status == 503 and SECRET not in json.dumps(body) + "".join(capsys.readouterr())


def test_one_address_can_only_ask_so_often(server, monkeypatch):
    monkeypatch.setattr(google_tools, "PER_HOUR", 2)
    assert [ask(server, CODE)[0] for _ in range(3)] == [200, 200, 429]
    assert ask(server, CODE, "5.6.7.8")[0] == 200 and len(server.asked) == 3


def test_a_server_without_a_client_offers_and_answers_nothing(server):
    server.api.settings = settings.Settings()
    assert "google_tools" not in Client(server).ok("GET", "/v1/server", auth=False, sign=False)
    assert ask(server, CODE)[0] == 404


def test_the_public_half_is_told_and_the_secret_is_not(server):
    told = Client(server).ok("GET", "/v1/server", auth=False, sign=False)
    assert told["google_tools"] == {"client_id": CID, "services": ["google_calendar", "gmail"]}
    assert SECRET not in json.dumps(told) and SECRET not in repr(server.api.settings)


def test_no_answer_from_google_is_a_passing_trouble(monkeypatch):
    def down(*a, **k):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    assert google_tools._post(CODE) == (503, {})
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Page(b"<html>"))
    assert google_tools._post(CODE) == (502, {})


class _Page:
    status = 200

    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        return self.raw


def test_the_owners_settings(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text(SECRET)
    secret.chmod(0o600)

    def load(services):
        (tmp_path / "config.toml").write_text(f"[server.google_tools]\nclient_id = '{CID}'\nclient_secret_file = '{secret.as_posix()}'\nservices = {services}\n")
        return settings.load(tmp_path)

    assert load('["gmail"]').google_tools == settings.GoogleTools(CID, SECRET, ("gmail",))
    for wrong in ("[]", '["mail"]', '"gmail"'):
        s = load(wrong)
        assert s.google_tools is None and "services" in s.problems[0]


# ----------------------------------------------------------------------------------------- the computer
def connect(name="gmail:own"):
    cid, secret = oauth.client_to_connect(name, "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")
    return oauth.exchange(gmail.auth(), name, cid, secret, "4/abc", "http://127.0.0.1:50123/callback", VERIFIER)


def test_signing_in_and_renewing_go_by_way_of_the_server(here, server):
    connect()
    row = store.get("gmail:own")
    assert row["access_token"] == "at-1" and row["shared"] == CID and SECRET not in json.dumps(row)
    server.answer = (200, {"access_token": "at-2", "expires_in": 3599})
    store.save("gmail:own", expires_at=1.0)
    assert gmail.token("own") == "at-2" and store.get("gmail:own")["refresh_token"] == "rt-1"
    assert [p for p, _ in here] == ["/v1/server", google_tools.PATH, google_tools.PATH]
    assert all("client_secret" not in (d or {}) for _, d in here)


def test_what_was_signed_in_with_one_client_is_renewed_with_that_one(here, monkeypatch):
    connect()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "mine.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "sk-test-mine")
    assert oauth.client("gmail:own", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") == (CID, shared_google.SECRET)
    mine = ("mine.apps.googleusercontent.com", "sk-test-mine")
    assert oauth.client_to_connect("gmail:own", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") == mine
    monkeypatch.setattr(httpx, "post", lambda url, data=None, **k: httpx.Response(200, json=TOKENS))
    connect()
    assert oauth.client("gmail:own", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") == mine


def test_an_ended_sign_in_is_told_without_the_advice_for_ones_own_client(here, server):
    connect()
    server.answer = (400, {"error": "invalid_grant"})
    store.save("gmail:own", expires_at=1.0)
    with pytest.raises(ToolError) as e:
        gmail.token("own")
    assert "Publish app" not in str(e.value) and oauth.needs_sign_in("gmail:own")


def test_a_busy_server_ends_no_sign_in(here, server):
    connect()
    server.answer = (503, {})
    store.save("gmail:own", expires_at=1.0)
    with pytest.raises(ToolError, match="still good"):
        gmail.token("own")
    assert not oauth.needs_sign_in("gmail:own")


def test_only_what_google_allowed_it_for_is_offered(here):
    assert shared_google.client("google_calendar")[0] == CID and shared_google.client("google_workspace") == ("", "")
    assert len(here) == 1  # asked once, then remembered


def test_no_server_and_a_browser_offer_nothing(here, monkeypatch):
    monkeypatch.setattr(hosts, "place", lambda: hosts.WEB)
    assert shared_google.offered() == {} and not here
    monkeypatch.undo()
    monkeypatch.setattr(shared_google, "_known", (0.0, {}))

    def down(*a, **k):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", down)
    assert shared_google.offered() == {}


def test_it_does_not_travel_to_the_cloud(here):
    from alice.sync import connections

    connect()
    assert connections.here() == {}


def test_the_health_check_sends_nobody_to_google_cloud(here):
    from alice import doctor
    from alice.config import load_config

    cfg = load_config()
    assert "alice connect google_calendar" in doctor.check_calendar(cfg, network=False).fix
    store.save("google_calendar", access_token="at-1", refresh_token="rt-1", expires_at=1.0, shared=CID, refresh_dead=oauth._fingerprint("rt-1"))
    check = doctor.check_calendar(cfg, network=False)
    assert check.status == "fail" and "alice connect google_calendar" in check.fix and "Publish app" not in check.fix
