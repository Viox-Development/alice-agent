"""A model released today shows in the model lists by itself (Opus 5.6 was missing while Opus 5.5 showed).

CLIProxyAPI offers the models of a catalog it downloads when it starts and every three hours; ALICE now asks it to look
again when a model list is opened. The proxy, the providers and the network are faked."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from alice.app import cliproxy
from alice.config import Config, default_config_dict
from alice.providers import chatgpt
from alice.providers.anthropic_api import server_fallback
from alice.providers.router import Router
from tests.conftest import FakeProvider, make_config

PROXY = {"cliproxy": {"base_url": "http://127.0.0.1:8317/v1", "api_key_env": "", "auto": False,
                      "models": ["claude-opus-5-5"]},
         "cliproxy-claude": {"base_url": "http://127.0.0.1:8317", "api_key_env": "", "auto": False,
                             "kind": "anthropic", "models": ["claude-opus-5-5"]}}


@pytest.fixture
def proxy(tmp_path, monkeypatch):
    """A proxy whose catalog on the internet already has Opus 5.6, while it still offers what it read hours ago."""
    home = tmp_path / "cliproxy"
    home.mkdir()
    (home / "keys.txt").write_text("api_key=client-key\nmanagement_key=mgmt-key\n", encoding="utf-8")
    monkeypatch.setattr(cliproxy, "home", lambda: home)
    monkeypatch.setattr(cliproxy, "_models_cache", {"at": 0.0, "ids": [], "owners": {}})
    monkeypatch.setattr(cliproxy, "_catalog_cache", {"at": 0.0})
    state = SimpleNamespace(offers=["claude-opus-5-5", "gpt-6.1-terra"], refreshes=0, status=200, up=True,
                            catalog=threading.Event())  # set: the catalog can be downloaded
    state.catalog.set()

    def answer(request: httpx.Request) -> httpx.Response:
        if not state.up:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m, "owned_by": "x"} for m in state.offers]})
        if (request.method, request.url.path) == ("POST", "/v8/management/models/refresh"):
            assert request.headers["authorization"] == "Bearer mgmt-key"
            state.refreshes += 1
            assert state.catalog.wait(5)
            if state.status != 404 and "claude-opus-5-6" not in state.offers:
                state.offers.append("claude-opus-5-6")
            return httpx.Response(state.status, json={"ok": state.status == 200})
        return httpx.Response(200, json={"files": []})

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(cliproxy, "httpx", SimpleNamespace(
        Client=lambda timeout: httpx.Client(transport=transport, timeout=timeout)))
    return state


def _settle() -> None:
    end = time.monotonic() + 5
    while cliproxy._refreshing and time.monotonic() < end:
        time.sleep(0.01)
    assert not cliproxy._refreshing


def _router(providers=None) -> Router:
    cfg = make_config({"brain": ["auto"]}, providers=providers or PROXY)
    fakes = {n: FakeProvider(n, []) for n in cfg.providers()}
    r = Router(cfg, provider_factory=lambda pc: fakes[pc.name], sleep=lambda s: None, auto_cache={})
    r._real_clients = True
    return r


def _rows(r: Router) -> dict[str, dict]:
    return {m["ref"]: m for p in r.catalog_view() for m in p["models"]}


def test_opening_the_list_brings_a_model_released_since_the_proxy_started(proxy):
    r = _router()
    proxy.catalog.clear()
    assert "cliproxy:claude-opus-5-6" not in _rows(r)  # answered at once with what is known
    assert r.catalogs_refreshing()  # and the page knows to ask again
    proxy.catalog.set()
    _settle()
    assert not r.catalogs_refreshing()
    rows = _rows(r)
    assert {"cliproxy:claude-opus-5-6", "cliproxy-claude:claude-opus-5-6"} <= set(rows)
    # The newest Opus is the one the menu shows, on the native endpoint; 5.5 stays under "More models".
    assert rows["cliproxy-claude:claude-opus-5-6"]["main"] and not rows["cliproxy-claude:claude-opus-5-5"]["main"]
    assert "cliproxy-claude:gpt-6.1-terra" not in rows  # the Claude endpoint is for the Claude accounts' models
    assert proxy.refreshes == 1  # a second open within ten minutes does not ask again


def test_a_native_catalog_read_before_the_release_does_not_retire_the_new_model(proxy):
    providers = {**PROXY, "cliproxy-claude": {**PROXY["cliproxy-claude"], "models": []}}
    r = _router(providers)
    r._catalog_cache["cliproxy-claude"] = (time.monotonic(), {"cliproxy-claude:claude-opus-5-5"})
    r._catalog_ids["cliproxy-claude"] = {"claude-opus-5-5"}
    _rows(r)
    _settle()
    assert "cliproxy-claude:claude-opus-5-6" in _rows(r)
    assert r.retired("cliproxy-claude:claude-opus-4-1")


def test_an_error_for_one_catalog_still_shows_what_the_others_brought(proxy):
    proxy.status = 502
    cliproxy.refresh_catalog(_now=True)
    assert "claude-opus-5-6" in cliproxy.live_models()


@pytest.mark.parametrize("problem", ["old proxy", "proxy off"])
def test_a_refresh_that_fails_keeps_the_list_and_is_tried_again_in_a_minute(proxy, problem):
    assert cliproxy.live_models() == ["claude-opus-5-5", "gpt-6.1-terra"]
    proxy.status, proxy.up = 404, problem == "old proxy"
    cliproxy.refresh_catalog(_now=True)
    assert cliproxy.live_models() == ["claude-opus-5-5", "gpt-6.1-terra"]
    left = cliproxy.CATALOG_REFRESH - (time.monotonic() - cliproxy._catalog_cache["at"])
    assert 0 < left <= 60


def test_the_claude_api_lists_what_it_offers_without_names_in_the_config(monkeypatch):
    """The paid Claude API had four names written in the default config, so it stayed on Opus 5.5 too."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    cfg = Config(default_config_dict())
    assert not cfg.providers()["anthropic"].models
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: [{"id": "claude-opus-7"}]
                        if name == "anthropic" else [])
    r = Router(cfg, provider_factory=lambda pc: FakeProvider(pc.name, []), sleep=lambda s: None, auto_cache={})
    r._real_clients = True
    assert "anthropic:claude-opus-7" in _rows(r)
    assert not any(ref.startswith("anthropic:") for ref in r.chain("brain"))  # paid: still picked by hand only


def test_a_chatgpt_list_is_read_again_after_an_hour(monkeypatch):
    """Once read, the account's list was only read again by the daily measurement."""
    started: list = []
    monkeypatch.setattr(chatgpt.threading, "Thread", lambda *a, **k: SimpleNamespace(
        start=lambda: (started.append(1), chatgpt._fetching.release())))
    monkeypatch.setattr(chatgpt, "MODELS_MAX_AGE", 3600.0)
    account = {"models": ["gpt-6.1-terra"], "models_tried": time.time() - 60}
    monkeypatch.setattr(chatgpt, "load_auth", lambda: account)
    monkeypatch.setattr(chatgpt, "_update_active", lambda **kw: account.update(kw))
    chatgpt.ensure_models(SimpleNamespace())
    assert not started
    account["models_tried"] = time.time() - chatgpt.MODELS_MAX_AGE - 1
    chatgpt.ensure_models(SimpleNamespace())
    chatgpt.ensure_models(SimpleNamespace())
    assert len(started) == 1


@pytest.mark.parametrize("model, yes", [
    ("claude-opus-5-6", True), ("claude-opus-5-5", True), ("claude-opus-5", True), ("claude-opus-6", True),
    ("claude-sonnet-5-6", True), ("claude-sonnet-5-5", True), ("claude-fable-5-1", True), ("claude-fable-5-2", True),
    ("claude-sonnet-5", False), ("claude-fable-5", False), ("claude-haiku-5-5", False), ("claude-opus-4-8", False),
    ("claude-opus-4-20250514", False), ("gpt-6.1-terra", False)])
def test_new_versions_get_the_server_side_fallback(model, yes):
    assert server_fallback(model) is yes
