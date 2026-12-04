"""`alice connect` (alice/connect/cli.py): listing, unknown names, --test, API-key readiness, the OAuth flow and Gmail
accounts. The OAuth flow runs for real on a loopback port, with the browser and the token endpoint faked: no browser
opens and nothing reaches the network. Secrets in these tests are obviously fake."""

from __future__ import annotations

import io
import os
import stat
import threading
import urllib.parse
import urllib.request

import pytest
from rich.console import Console

from alice.connect import cli, oauth, store
from alice.connect import manifest as mf

CLIENT_SECRET = "cs-test-0000-secret"
ACCESS = "at-test-0000-access"
REFRESH = "rt-test-0000-refresh"

OAUTH_DEF = """
name = "svc"
title = "Svc"
description = "Test service"
base_url = "https://api.example.com"

[auth]
kind = "oauth2"
client_id_env = "SVC_CLIENT_ID"
client_secret_env = "SVC_CLIENT_SECRET"
authorize_url = "https://auth.example.com/authorize"
token_url = "https://auth.example.com/token"
scopes = ["read"]
help = "make an app at auth.example.com"

[actions.me]
summary = "Who am I"
path = "/me"
"""

KEY_DEF = """
name = "keyed"
title = "Keyed"
description = "Needs an API key"
base_url = "https://api.example.com"

[auth]
kind = "api_key"
env = "KEYED_API_KEY"
place = "header"
name = "X-Key"
help = "get one at example.com/keys"

[actions.list]
summary = "List"
path = "/list"
[actions.ping]
summary = "Ping"
path = "/ping"
"""


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=300, highlight=False, color_system=None))
    return buf.getvalue


@pytest.fixture
def defs(tmp_path, monkeypatch):
    d = tmp_path / "connect"
    d.mkdir()
    (d / "svc.toml").write_text(OAUTH_DEF, encoding="utf-8")
    (d / "keyed.toml").write_text(KEY_DEF, encoding="utf-8")
    monkeypatch.setattr(mf, "user_dir", lambda: d)
    for k in ("SVC_CLIENT_ID", "SVC_CLIENT_SECRET", "KEYED_API_KEY", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    return d


class TokenEndpoint:
    """Stands in for httpx.post to the token URL."""

    def __init__(self, status=200, body=None):
        self.status, self.body = status, body or {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600}
        self.posted: list[dict] = []

    def __call__(self, url, data=None, headers=None, timeout=None):
        self.posted.append({"url": url, **(data or {})})
        status, body = self.status, self.body

        class Resp:
            status_code = status
            text = str(body)

            def json(self):
                return body

        return Resp()


def fake_browser(answer: str = "code"):
    """A browser that plays the service: it reads the permission URL and calls the loopback redirect back."""
    seen: list[str] = []

    def open_browser(url: str):
        seen.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        back = q["redirect_uri"][0]
        query = (f"code=KOD&state={q['state'][0]}" if answer == "code" else
                 f"error=access_denied&state={q['state'][0]}")

        def hit():
            try:
                urllib.request.urlopen(f"{back}?{query}", timeout=5).read()
            except Exception:  # noqa: BLE001 - the error page answers 4xx
                pass

        threading.Thread(target=hit, daemon=True).start()

    return open_browser, seen


@pytest.fixture
def flow(monkeypatch):
    """Route every oauth.authorize call through the fake browser and token endpoint."""
    import httpx

    state = {"answer": "code", "token": TokenEndpoint(), "urls": []}
    real = oauth.authorize

    def authorize(auth, name, client_id, client_secret="", timeout=240.0, open_browser=None, emit=None):
        browser, seen = fake_browser(state["answer"])
        try:
            return real(auth, name, client_id, client_secret, timeout=10, open_browser=browser, emit=emit)
        finally:
            state["urls"] += seen

    monkeypatch.setattr(oauth, "authorize", authorize)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: state["token"](*a, **k))
    return state


def no_secrets(text: str) -> None:
    for secret in (CLIENT_SECRET, ACCESS, REFRESH):
        assert secret not in text


# connect_cmd ------------------------------------------------------------------------------------------------------

def test_no_arguments_lists_connections_and_readiness(defs, out, monkeypatch):
    monkeypatch.setenv("KEYED_API_KEY", "k-test-0000")
    assert cli.connect_cmd([]) == 0
    text = out()
    assert "Connections" in text and "keyed" in text and "svc" in text and "oauth2" in text
    assert "alice connect <name> --test <action>" in text
    no_secrets(text)
    assert "k-test-0000" not in text


def test_list_with_no_definitions(out, monkeypatch, tmp_path):
    monkeypatch.setattr(mf, "user_dir", lambda: tmp_path / "empty")
    monkeypatch.setattr(mf, "discover", lambda cfg: ({}, []))
    assert cli.connect_cmd([]) == 0
    assert "no connections defined" in out()


def test_broken_definition_is_reported_and_skipped(defs, out):
    (defs / "broken.toml").write_text("name = \n", encoding="utf-8")
    assert cli.connect_cmd([]) == 0
    assert "definition skipped" in out() and "keyed" in out()


def test_unknown_connection(defs, out):
    assert cli.connect_cmd(["nope"]) == 1
    assert "no such connection" in out() and "nope" in out()


def test_new_needs_a_name(defs, out):
    assert cli.connect_cmd(["--new"]) == 2
    assert "a name is needed" in out()


def test_api_key_connection_ready_and_not_ready(defs, out, monkeypatch):
    assert cli.connect_cmd(["keyed"]) == 1
    assert "KEYED_API_KEY" in out() and "get one at example.com/keys" in out()
    monkeypatch.setenv("KEYED_API_KEY", "k-test-0000")
    assert cli.connect_cmd(["keyed"]) == 0
    assert "Actions: list, ping" in out() and "k-test-0000" not in out()


def test_test_action_errors(defs, out, monkeypatch):
    from alice.connect.runner import ConnectError

    monkeypatch.setenv("KEYED_API_KEY", "k-test-0000")
    assert cli.connect_cmd(["keyed", "--test", "ping", "--arg", "novalue"]) == 2
    assert "NAME=VALUE" in out()

    def failing(m, act, args):
        raise ConnectError("HTTP 401: bad key")

    monkeypatch.setattr(cli, "call", failing)
    assert cli.connect_cmd(["keyed", "--test", "ping"]) == 1
    assert "HTTP 401: bad key" in out()


def test_test_action_passes_arguments(defs, out, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "call", lambda m, act, args: seen.update(name=m.name, act=act.name, args=args) or
                        {"ok": "yes"})
    assert cli.connect_cmd(["keyed", "--test", "list", "--arg", "q=a=b", "--arg", "n=2"]) == 0
    assert seen == {"name": "keyed", "act": "list", "args": {"q": "a=b", "n": "2"}}


def test_logout(defs, out):
    assert cli.connect_cmd(["svc", "--logout"]) == 0
    assert "there was no stored token" in out()
    store.save("svc", access_token=ACCESS)
    assert cli.connect_cmd(["svc", "--logout"]) == 0
    assert "token deleted" in out() and store.get("svc") == {}


# OAuth ------------------------------------------------------------------------------------------------------------

def test_oauth_without_client_id_explains_where_to_put_it(defs, out, flow):
    assert cli.connect_cmd(["svc"]) == 1
    assert "no SVC_CLIENT_ID" in out() and "make an app at auth.example.com" in out()
    assert flow["urls"] == [] and store.get("svc") == {}


def test_oauth_success_saves_the_token_owner_only(defs, out, flow, monkeypatch):
    monkeypatch.setenv("SVC_CLIENT_ID", "cid-test")
    monkeypatch.setenv("SVC_CLIENT_SECRET", CLIENT_SECRET)
    assert cli.connect_cmd(["svc"]) == 0
    row = store.get("svc")
    assert row["access_token"] == ACCESS and row["refresh_token"] == REFRESH
    posted = flow["token"].posted[0]
    assert posted["client_id"] == "cid-test" and posted["client_secret"] == CLIENT_SECRET and posted["code"] == "KOD"
    assert "client_secret" not in flow["urls"][0] and CLIENT_SECRET not in flow["urls"][0]  # never in the browser URL
    text = out()
    assert "Svc connected" in text and "Actions: me" in text
    no_secrets(text)
    if os.name != "nt":
        assert stat.S_IMODE(store.path().stat().st_mode) == 0o600


def test_oauth_cancelled_by_the_user_saves_nothing(defs, out, flow, monkeypatch):
    monkeypatch.setenv("SVC_CLIENT_ID", "cid-test")
    flow["answer"] = "deny"
    assert cli.connect_cmd(["svc"]) == 1
    assert "authorization failed" in out() and "access_denied" in out()
    assert store.get("svc") == {} and flow["token"].posted == []


def test_oauth_failed_exchange_saves_nothing(defs, out, flow, monkeypatch):
    monkeypatch.setenv("SVC_CLIENT_ID", "cid-test")
    monkeypatch.setenv("SVC_CLIENT_SECRET", CLIENT_SECRET)
    flow["token"] = TokenEndpoint(400, {"error": "invalid_grant"})
    assert cli.connect_cmd(["svc"]) == 1
    assert "could not get the token (HTTP 400)" in out() and "invalid_grant" in out()
    assert store.get("svc") == {}
    no_secrets(out())


def test_oauth_answer_without_an_access_token_saves_nothing(defs, out, flow, monkeypatch):
    monkeypatch.setenv("SVC_CLIENT_ID", "cid-test")
    flow["token"] = TokenEndpoint(200, {"token_type": "Bearer"})
    assert cli.connect_cmd(["svc"]) == 1
    assert "access_token" in out() and store.get("svc") == {}


# Gmail ------------------------------------------------------------------------------------------------------------

def test_gmail_without_accounts(out):
    assert cli.connect_cmd(["gmail"]) == 1
    assert "no Gmail account connected" in out() and "--account personal" in out()


def test_gmail_lists_accounts_with_their_address(out):
    store.save("gmail:personal", access_token=ACCESS, email="me@example.com")
    store.save("gmail:school", access_token=ACCESS)
    store.save("gmail:half", email="nothing@example.com")  # no token: not a connected account
    assert cli.connect_cmd(["gmail"]) == 0
    text = out()
    assert "personal" in text and "me@example.com" in text and "school" in text and "half" not in text
    no_secrets(text)


def test_gmail_missing_client_id(out, defs):
    assert cli.connect_cmd(["gmail", "--account", "personal"]) == 1
    assert "could not connect" in out() and "GOOGLE_CLIENT_ID" in out()
    assert store.get("gmail:personal") == {}


def test_gmail_connects_and_records_the_address(out, defs, flow, monkeypatch):
    from alice.tools import gmail

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gid-test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setattr(gmail, "_get", lambda account, path: {"emailAddress": "me@example.com"})
    assert cli.connect_cmd(["gmail", "--account", "personal"]) == 0
    row = store.get("gmail:personal")
    assert row["access_token"] == ACCESS and row["email"] == "me@example.com"
    assert "connected: personal (me@example.com)" in out()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(flow["urls"][0]).query)
    assert q["access_type"] == ["offline"] and "gmail.modify" in q["scope"][0]
    no_secrets(out())


def test_gmail_reconnecting_replaces_the_old_token(out, defs, flow, monkeypatch):
    from alice.tools import gmail

    store.save("gmail:personal", access_token="at-test-old", refresh_token="rt-test-old", email="me@example.com")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gid-test")

    def profile_fails(account, path):
        raise RuntimeError("profile unavailable")

    monkeypatch.setattr(gmail, "_get", profile_fails)
    assert cli.connect_cmd(["gmail", "--account", "personal"]) == 0
    row = store.get("gmail:personal")
    assert row["access_token"] == ACCESS and row["refresh_token"] == REFRESH
    assert row.get("email") == "me@example.com"  # kept when the profile can't be read
    assert out().rstrip().endswith("connected: personal")


def test_gmail_logout(out):
    assert cli.connect_cmd(["gmail", "--account", "school", "--logout"]) == 0
    assert "no account was connected" in out()
    store.save("gmail:school", access_token=ACCESS)
    assert cli.connect_cmd(["gmail", "--account", "school", "--logout"]) == 0
    assert "account connection removed" in out() and store.get("gmail:school") == {}
