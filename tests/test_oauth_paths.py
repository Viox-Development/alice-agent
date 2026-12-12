"""The failure paths of alice/connect/oauth.py: the callback page, a busy redirect port, a token endpoint that is
down or answers with something other than JSON, and the refresh-token lock. No browser and no network: the loopback
server is faked where the test is not about it."""
from __future__ import annotations

import socket
import urllib.error
import urllib.request

import httpx
import pytest

from alice import i18n
from alice.connect import manifest as mf
from alice.connect import oauth, store
from alice.localhttp import LocalThreadingHTTPServer

AUTH = mf.Auth(kind="oauth2", client_id_env="X_ID", authorize_url="https://s.example/a?x=1",
               token_url="https://s.example/t", pkce=False)


class Resp:
    def __init__(self, status=200, body=None, text="", bad_json=False):
        self.status_code, self._body, self.text, self._bad = status, body, text, bad_json

    def json(self):
        if self._bad:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._body


class FakeServer:
    """Stands in for the loopback server: the 'browser' below fills in the callback's result itself."""
    daemon_threads = False

    def __init__(self, addr, handler):
        self.server_address = ("127.0.0.1", 5999)

    def serve_forever(self, poll_interval=0.5):
        pass

    def shutdown(self):
        pass

    def server_close(self):
        pass


@pytest.fixture
def fake_loopback(monkeypatch):
    monkeypatch.setattr(oauth, "LocalThreadingHTTPServer", FakeServer)


def _browser(result, seen=None):
    def open_browser(url):
        if seen is not None:
            seen.append(url)
        oauth._Catcher.result = result
        oauth._Catcher.done.set()
    return open_browser


# ------------------------------------------------------------------ callback page
def _get(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, ""


@pytest.fixture
def catcher(monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", lambda *a: pytest.fail("no reverse lookup on start (#575)"))
    oauth._Catcher.result = {}
    oauth._Catcher.want_state = "S1"
    oauth._Catcher.done = oauth.threading.Event()
    srv = LocalThreadingHTTPServer(("127.0.0.1", 0), oauth._Catcher)
    srv.daemon_threads = True
    t = oauth.threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()
    oauth._Catcher.result = {}


def test_opening_the_callback_again_keeps_the_first_code(catcher):
    assert _get(catcher, "/callback?code=K1&state=S1")[0] == 200
    status, page = _get(catcher, "/callback?code=K2&state=WRONG")  # a refresh of the tab, or a second redirect
    assert status == 200 and "Connected" in page
    assert oauth._Catcher.result == {"code": "K1"}


def test_a_callback_without_a_code_says_so(catcher):
    status, page = _get(catcher, "/callback?state=S1")
    assert status == 200 and "Failed" in page and "the code did not come back" in page
    assert oauth._Catcher.result == {"error": "the code did not come back"} and oauth._Catcher.done.is_set()


def test_the_provider_error_is_shown_and_other_paths_get_404(catcher):
    assert _get(catcher, "/favicon.ico")[0] == 404 and not oauth._Catcher.done.is_set()
    assert "access_denied" in _get(catcher, "/callback?error=access_denied&state=S1")[1]


def test_the_callback_page_follows_the_language(catcher):
    i18n.set_language("tr")
    try:
        assert "kod gelmedi" in _get(catcher, "/callback?state=S1")[1]
    finally:
        i18n.set_language(None)


# ---------------------------------------------------------------------- authorize
def test_a_busy_redirect_port_is_explained(monkeypatch):
    def busy(addr, handler):
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(oauth, "LocalThreadingHTTPServer", busy)
    with pytest.raises(oauth.OAuthError, match=r"port 8888.*Close the program using that port"):
        oauth.authorize(mf.Auth(kind="oauth2", redirect_port=8888, authorize_url="https://s.example/a",
                                token_url="https://s.example/t"), "svc", "cid", open_browser=lambda u: None)


def test_authorize_without_pkce_sends_the_secret_and_no_verifier(fake_loopback, monkeypatch):
    posted, seen = {}, []

    def post(url, data=None, headers=None, timeout=None):
        posted.update(data)
        return Resp(body={"access_token": "AT", "scope": "read"})

    monkeypatch.setattr(httpx, "post", post)
    said: list[str] = []
    tok = oauth.authorize(AUTH, "svc", "cid", client_secret="sk-test-0000", open_browser=_browser({"code": "K"}, seen),
                          emit=said.append, timeout=2)
    assert tok["access_token"] == "AT" and tok["expires_at"] == 0.0 and tok["refresh_token"] == ""
    assert posted["client_secret"] == "sk-test-0000" and "code_verifier" not in posted
    assert seen[0].startswith("https://s.example/a?x=1&") and "code_challenge" not in seen[0]
    assert said[-1] == "connection done" and "127.0.0.1:5999/callback" in said[0]


def test_authorization_refused_in_the_browser(fake_loopback, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("no token request after a refusal"))
    with pytest.raises(oauth.OAuthError, match="authorization failed: access_denied"):
        oauth.authorize(AUTH, "svc", "cid", open_browser=_browser({"error": "access_denied"}), timeout=2)


def test_token_endpoint_unreachable(fake_loopback, monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", down)
    with pytest.raises(oauth.OAuthError, match="could not get the token: connection refused"):
        oauth.authorize(AUTH, "svc", "cid", open_browser=_browser({"code": "K"}), timeout=2)


def test_token_endpoint_error_status(fake_loopback, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: Resp(400, text='{"error":"invalid_client"}'))
    with pytest.raises(oauth.OAuthError, match=r"HTTP 400\): \{\"error\":\"invalid_client\"\}"):
        oauth.authorize(AUTH, "svc", "cid", open_browser=_browser({"code": "K"}), timeout=2)
    assert store.get("svc") == {}


@pytest.mark.parametrize("resp", [Resp(200, text="<html>proxy error</html>", bad_json=True), Resp(200, body=["x"])])
def test_a_token_response_that_is_not_a_json_object_is_an_oauth_error(fake_loopback, monkeypatch, resp):
    """Callers catch only OAuthError: a JSONDecodeError used to escape them (a proxy's HTML page, a wrong URL)."""
    monkeypatch.setattr(httpx, "post", lambda *a, **k: resp)
    with pytest.raises(oauth.OAuthError, match=r"the token response is not JSON \(HTTP 200\)") as e:
        oauth.authorize(AUTH, "svc", "cid", open_browser=_browser({"code": "K"}), timeout=2)
    assert "proxy error" not in str(e.value)  # the body is not echoed: it may carry a token
    assert store.get("svc") == {}


@pytest.mark.parametrize("body, shown", [
    ({"error": "invalid_grant", "error_description": "Bad code"}, "Bad code"),
    ({"error": "invalid_grant"}, "invalid_grant"),
    ({"refresh_token": "rt-secret-0000", "token_type": "Bearer"}, "refresh_token, token_type"),
])
def test_no_access_token_names_the_error_but_never_echoes_a_token(fake_loopback, monkeypatch, body, shown):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: Resp(body=body))
    with pytest.raises(oauth.OAuthError) as e:
        oauth.authorize(AUTH, "svc", "cid", open_browser=_browser({"code": "K"}), timeout=2)
    assert str(e.value) == f"the response has no access_token: {shown}"
    assert "rt-secret" not in str(e.value) and store.get("svc") == {}


# ------------------------------------------------------------------------ refresh
def test_refresh_without_a_refresh_token():
    with pytest.raises(oauth.OAuthError, match="no refresh token; connect again: alice connect svc"):
        oauth.refresh(AUTH, "svc", "cid")


def test_refresh_success_keeps_the_old_refresh_token(monkeypatch):
    store.save("svc", access_token="old", refresh_token="RT")
    posted = {}

    def post(url, data=None, headers=None, timeout=None):
        posted.update(data)
        return Resp(body={"access_token": "new", "expires_in": 60})

    monkeypatch.setattr(httpx, "post", post)
    row = oauth.refresh(AUTH, "svc", "cid", "sk-test-0000")
    assert row["access_token"] == "new" and row["refresh_token"] == "RT" and row["expires_at"] > row["obtained_at"]
    assert posted == {"grant_type": "refresh_token", "refresh_token": "RT", "client_id": "cid",
                      "client_secret": "sk-test-0000"}


def test_refresh_endpoint_unreachable(monkeypatch):
    store.save("svc", refresh_token="RT")

    def down(*a, **k):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(httpx, "post", down)
    with pytest.raises(oauth.OAuthError, match="^could not refresh the token: no route$"):
        oauth.refresh(AUTH, "svc", "cid")
    assert not oauth.needs_sign_in("svc")


@pytest.mark.parametrize("text, why", [
    ('{"error":"invalid_grant","error_description":"Token has been expired or revoked."}', "expired or revoked"),
    ('{"error":"invalid_grant"}', "invalid"),
])
def test_a_dead_refresh_token_is_locked_until_the_next_sign_in(monkeypatch, text, why):
    store.save("svc", refresh_token="RT")
    calls = []

    def post(*a, **k):
        calls.append(1)
        return Resp(400, text=text)

    monkeypatch.setattr(httpx, "post", post)
    for _ in range(2):  # the second try does not ask the provider again
        with pytest.raises(oauth.OAuthError, match=f"the sign-in is invalid.*refresh token: {why}\\)"):
            oauth.refresh(AUTH, "svc", "cid")
    assert len(calls) == 1 and oauth.needs_sign_in("svc")
    store.save("svc", refresh_token="RT2")  # signed in again: a new token lifts the lock
    assert not oauth.needs_sign_in("svc")


def test_other_refresh_errors_are_not_locked(monkeypatch):
    store.save("svc", refresh_token="RT")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: Resp(401, text='{"error":"unauthorized_client"}'))
    with pytest.raises(oauth.OAuthError, match=r"HTTP 401.*Connect again: alice connect svc"):
        oauth.refresh(AUTH, "svc", "cid")
    assert not oauth.needs_sign_in("svc")


def test_a_refresh_response_that_is_not_json_is_an_oauth_error(monkeypatch):
    store.save("svc", access_token="old", refresh_token="RT")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: Resp(200, text="", bad_json=True))
    with pytest.raises(oauth.OAuthError, match="not JSON"):
        oauth.refresh(AUTH, "svc", "cid")
    assert store.get("svc")["access_token"] == "old"


# ------------------------------------------------------------------ dead message
def test_dead_message_for_a_gmail_account_and_a_plain_connection():
    gm = oauth.dead_message("gmail:work")
    assert "alice connect gmail --account work" in gm and "'In production'" in gm and "refresh token)" in gm
    plain = oauth.dead_message("spotify", "invalid")
    assert "alice connect spotify" in plain and "refresh token: invalid)" in plain and "Google" not in plain
    assert "'Testing'" in oauth.dead_message("google_calendar")
