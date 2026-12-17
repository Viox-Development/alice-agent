"""The versioned API the phone app's bundled UI uses (#1214): /api/v1/<x> answers as /api/<x>, the hello says what
the core speaks and needs, and the app's origin may call it across origins (with the key) while other origins and
the unversioned API stay closed to it."""

from __future__ import annotations

import httpx
import pytest

from alice.app import server
from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config

APP = server.APP_ORIGIN


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(st, owns_state=False).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], timeout=10)
    yield st, client
    client.close()
    srv.stop()
    st.shutdown()


def test_hello_says_the_api_versions_and_the_oldest_app(app):
    st, c = app
    r = c.get("/api/v1/hello", headers={"X-Alice-Token": st.token})
    assert r.status_code == 200
    h = r.json()
    assert h["api_version"] == server.API_VERSION and server.API_VERSION in h["api_versions"]
    assert h["min_app_version"] == server.MIN_APP_VERSION
    assert h["core_version"] and h["lang"]
    assert r.headers["X-Alice-Api-Version"] == str(server.API_VERSION)


def test_hello_needs_the_key(app):
    _, c = app
    assert c.get("/api/v1/hello").status_code == 403
    assert c.get("/api/v1/hello", headers={"X-Alice-Token": "wrong"}).status_code == 403


def test_v1_answers_like_the_plain_api(app):
    st, c = app
    k = {"X-Alice-Token": st.token}
    plain, v1 = c.get("/api/sessions", headers=k), c.get("/api/v1/sessions", headers=k)
    assert plain.status_code == v1.status_code == 200
    assert plain.json() == v1.json()
    assert "X-Alice-Api-Version" not in plain.headers  # the old web UI's answers stay as they were
    # POST too
    assert c.post("/api/v1/client_error", headers=k, json={"text": "x"}).status_code == 200


def test_the_app_origin_reads_v1_answers(app):
    st, c = app
    r = c.get("/api/v1/state", headers={"X-Alice-Token": st.token, "Origin": APP})
    assert r.status_code == 200
    assert r.headers["Access-Control-Allow-Origin"] == APP
    assert "Origin" in r.headers["Vary"]
    assert "Access-Control-Allow-Credentials" not in r.headers  # the key is a header, never a cookie


def test_the_app_origin_still_needs_the_key(app):
    _, c = app
    r = c.get("/api/v1/state", headers={"Origin": APP})
    assert r.status_code == 403
    assert r.headers["Access-Control-Allow-Origin"] == APP  # so the app can read the refusal, not a network error


def test_preflight_for_the_app(app):
    _, c = app
    r = c.request("OPTIONS", "/api/v1/chat", headers={"Origin": APP, "Access-Control-Request-Method": "POST",
                                                       "Access-Control-Request-Headers": "x-alice-token,content-type",
                                                       "Access-Control-Request-Private-Network": "true"})
    assert r.status_code == 204
    assert r.headers["Access-Control-Allow-Origin"] == APP
    assert "X-Alice-Token" in r.headers["Access-Control-Allow-Headers"]
    assert "POST" in r.headers["Access-Control-Allow-Methods"]
    assert r.headers["Access-Control-Allow-Private-Network"] == "true"


def test_other_origins_and_the_plain_api_stay_closed(app):
    st, c = app
    k = {"X-Alice-Token": st.token}
    # a site in the phone's browser, even with the key
    assert c.get("/api/v1/state", headers={**k, "Origin": "https://evil.example"}).status_code == 403
    assert c.request("OPTIONS", "/api/v1/state", headers={"Origin": "https://evil.example"}).status_code == 403
    # the app's origin on the unversioned API (the old names are the PC page's, same origin only)
    assert c.get("/api/state", headers={**k, "Origin": APP}).status_code == 403
    assert c.request("OPTIONS", "/api/state", headers={"Origin": APP}).status_code == 403
    assert c.post("/api/client_error", headers={**k, "Origin": APP}, json={"text": "x"}).status_code == 403


def test_a_development_origin_from_the_environment(app, monkeypatch):
    st, c = app
    monkeypatch.setenv("ALICE_APP_ORIGINS", "http://127.0.0.1:9999/, http://localhost:1")
    assert "http://127.0.0.1:9999" in server.app_origins() and APP in server.app_origins()
    r = c.get("/api/v1/state", headers={"X-Alice-Token": st.token, "Origin": "http://127.0.0.1:9999"})
    assert r.status_code == 200 and r.headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:9999"


def test_the_pc_no_longer_serves_the_phone_app(app):
    """The app updates itself from GitHub Releases (#1214): the PC's old APK routes are gone."""
    st, c = app
    k = {"X-Alice-Token": st.token}
    for path in ("/api/phone/app", "/api/phone/app.apk", "/api/v1/phone/app", "/api/v1/phone/app.apk"):
        assert c.get(path, headers=k).status_code == 404, path


def test_event_stream_over_v1_is_readable_by_the_app(app):
    st, c = app
    with c.stream("GET", "/api/v1/events", params={"t": st.token}, headers={"Origin": APP}) as r:
        assert r.status_code == 200
        assert r.headers["Access-Control-Allow-Origin"] == APP
        first = next(r.iter_lines())
        assert first.startswith("data: ") and '"status"' in first
