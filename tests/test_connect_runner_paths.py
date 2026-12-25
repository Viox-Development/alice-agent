"""The connection runner's less travelled paths (alice/connect/runner.py): OAuth tokens that are missing, expired or
refused, readiness for each kind of login, header and bearer credentials, empty and header parameters, a path
placeholder with no parameter, cache eviction, odd Retry-After values, empty and non-JSON bodies, and how lists and
single objects are rendered for the model."""

from __future__ import annotations

import json
import time

import pytest

from alice.connect import oauth, runner, store
from alice.connect.manifest import Action, Auth, Manifest, Param


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    runner.cache_clear()
    monkeypatch.setattr(runner, "_sleep", lambda s: None)
    yield
    runner.cache_clear()


def oauth_manifest(**auth):
    return Manifest(
        name="drive",
        title="Drive",
        base_url="https://api.example.com",
        auth=Auth(kind="oauth2", client_id_env="DRIVE_ID", client_secret_env="DRIVE_SECRET", **auth),
    )


class Resp:
    def __init__(self, status=200, body=b"{}", headers=None):
        self.status_code, self.content, self.headers = status, body, headers or {}

    @property
    def text(self):
        return self.content.decode()

    def json(self):
        return json.loads(self.content)


class Client:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kw):
        self.calls.append({"method": method, "url": url, **kw})
        return self.responses.pop(0)


# ------------------------------------------------------------------ OAuth tokens
def test_token_for_a_connection_that_was_never_made():
    with pytest.raises(runner.ConnectError, match="Drive is not connected.*alice connect drive"):
        runner.token_for(oauth_manifest())


def test_token_for_an_expired_session_without_a_client_id(monkeypatch):
    monkeypatch.delenv("DRIVE_ID", raising=False)
    store.save("drive", access_token="old", refresh_token="r", expires_at=time.time() - 10)
    with pytest.raises(runner.ConnectError, match="DRIVE_ID is missing"):
        runner.token_for(oauth_manifest())


def test_token_for_turns_a_refused_refresh_into_a_connect_error(monkeypatch):
    monkeypatch.setenv("DRIVE_ID", " cid ")
    monkeypatch.setenv("DRIVE_SECRET", " sec ")
    store.save("drive", access_token="old", refresh_token="r", expires_at=time.time() - 10)
    seen: list = []

    def refused(auth, name, cid, secret):
        seen.append((name, cid, secret))
        raise oauth.OAuthError("invalid_grant")

    monkeypatch.setattr(oauth, "refresh", refused)
    with pytest.raises(runner.ConnectError, match="invalid_grant"):
        runner.token_for(oauth_manifest())
    assert seen == [("drive", "cid", "sec")]


def test_token_for_uses_the_refreshed_token(monkeypatch):
    monkeypatch.setenv("DRIVE_ID", "cid")
    store.save("drive", access_token="old", refresh_token="r", expires_at=time.time() - 10)
    monkeypatch.setattr(oauth, "refresh", lambda *a: {"access_token": "new"})
    assert runner.token_for(oauth_manifest()) == "new"


@pytest.mark.parametrize("writes", [False, True])
def test_a_401_renews_the_token_once_and_repeats_the_request(monkeypatch, writes):
    monkeypatch.setenv("DRIVE_ID", "cid")
    monkeypatch.setattr(oauth, "refresh", lambda *a: {"access_token": "new"})
    store.save("drive", access_token="old", refresh_token="r", expires_at=time.time() + 999)
    act = Action(name="x", path="/x", method="POST" if writes else "GET", writes=writes)
    client = Client(Resp(401), Resp(200, b'{"ok": 1}'))
    assert runner.call(oauth_manifest(), act, {}, client=client) == {"ok": 1}
    assert [c["headers"]["Authorization"] for c in client.calls] == ["Bearer old", "Bearer new"]
    client = Client(Resp(401), Resp(401))
    with pytest.raises(runner.ConnectError, match="permission denied"):  # it isn't about the token's age
        runner.call(oauth_manifest(), act, {}, client=client)
    assert len(client.calls) == 2


# ------------------------------------------------------------------ ready
def test_ready_for_each_kind_of_login(monkeypatch):
    assert runner.ready(Manifest(name="open"))[0] is True
    store.save("drive", access_token="t", expires_at=time.time() - 10)
    assert runner.ready(oauth_manifest()) == (False, "the session ended (alice connect drive)")
    store.save("drive", refresh_token="r")
    monkeypatch.setattr(oauth, "needs_sign_in", lambda name: True)
    ok, why = runner.ready(oauth_manifest())
    assert not ok and "sign in again (alice connect drive)" in why
    monkeypatch.setattr(oauth, "needs_sign_in", lambda name: False)
    assert runner.ready(oauth_manifest()) == (True, "connected")


# ------------------------------------------------------------------ build
def test_build_without_auth_adds_no_credentials():
    m = Manifest(name="open", base_url="https://x.test")
    req = runner.build(m, Action(name="a", path="items"), {})
    assert req["url"] == "https://x.test/items" and "Authorization" not in req["headers"]


def test_build_with_a_bearer_key(monkeypatch):
    monkeypatch.setenv("SVC_KEY", "k1")
    m = Manifest(name="svc", base_url="https://x.test", auth=Auth(kind="bearer", env="SVC_KEY"))
    assert runner.build(m, Action(name="a"), {})["headers"]["Authorization"] == "Bearer k1"


def test_build_with_an_oauth_token_in_the_header():
    store.save("drive", access_token="tok")
    req = runner.build(oauth_manifest(), Action(name="a", path="/files"), {})
    assert req["headers"]["Authorization"] == "Bearer tok"


def test_build_skips_empty_values_and_puts_header_params_in_the_headers():
    m = Manifest(name="open", base_url="https://x.test")
    act = Action(
        name="a",
        params={
            "q": Param(name="q"),
            "X-Trace": Param(name="X-Trace", into="header"),
            "page": Param(name="page", default=2),
        },
    )
    req = runner.build(m, act, {"q": "", "X-Trace": 7})
    assert req["params"] == {"page": 2} and req["headers"]["X-Trace"] == "7"


def test_build_with_a_path_placeholder_that_no_parameter_fills():
    m = Manifest(name="open", base_url="https://x.test")
    with pytest.raises(runner.ConnectError, match="open.a: yol parametresi eksik: id"):
        runner.build(m, Action(name="a", path="/items/{id}"), {})


# ------------------------------------------------------------------ call and _request
def test_the_cache_drops_the_oldest_entry_past_its_size(monkeypatch):
    monkeypatch.setattr(runner, "CACHE_MAX", 2)
    m = Manifest(name="open", base_url="https://x.test")
    act = Action(name="a", cache_seconds=60, params={"n": Param(name="n")})
    client = Client(*[Resp(body=json.dumps({"n": i}).encode()) for i in range(4)])
    for i in range(3):
        runner.call(m, act, {"n": i}, client=client)
    assert len(runner._cache) == 2
    assert runner.call(m, act, {"n": 2}, client=client) == {"n": 2}  # still cached
    assert runner.call(m, act, {"n": 0}, client=client) == {"n": 3}  # evicted: asked again
    assert len(client.calls) == 4


@pytest.mark.parametrize("raw, waited", [("soon", 1.0), ("", 1.0), ("2", 2.0)])
def test_retry_after_that_is_not_a_number_waits_one_second(monkeypatch, raw, waited):
    slept: list = []
    monkeypatch.setattr(runner, "_sleep", slept.append)
    m = Manifest(name="open", base_url="https://x.test")
    client = Client(Resp(429, b"", {"Retry-After": raw}), Resp(200, b'{"ok": 1}'))
    assert runner.call(m, Action(name="a"), {}, client=client) == {"ok": 1}
    assert slept == [waited]


def test_retry_wait_without_headers():
    assert runner._retry_wait(object()) == 1.0


def test_an_empty_body_is_an_empty_object_and_plain_text_comes_back_as_text():
    m = Manifest(name="open", base_url="https://x.test")
    assert runner.call(m, Action(name="a"), {}, client=Client(Resp(204, b""))) == {}
    assert runner.call(m, Action(name="b"), {}, client=Client(Resp(200, b"plain words"))) == "plain words"


# ------------------------------------------------------------------ render
def test_render_lists_rows_that_are_not_objects_as_short_text():
    act = Action(name="a", fields=["name"], limit=2)
    text = runner.render(["first", {"name": "second"}, "third"], act)
    assert text == "1. first\n2. name=second\n… 1 more results"


def test_render_shows_the_chosen_fields_of_a_single_object():
    act = Action(name="a", fields=["name", "owner.login", "missing"])
    assert runner.render({"name": "repo", "owner": {"login": "hayat"}}, act) == "name: repo\nowner.login: hayat"


def test_render_falls_back_to_json_when_no_chosen_field_is_there():
    act = Action(name="a", fields=["missing"])
    assert runner.render({"other": 1}, act) == json.dumps({"other": 1}, indent=1)
