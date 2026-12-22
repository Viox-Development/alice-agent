"""Settings → Models (#1100): models a provider no longer offers stay out of the list and the role orders, a retired
pick gets a warning and a replacement, each role picks models that fit it and keeps a hand-picked model across
restarts, and the page opens from what is already known instead of waiting on the providers.

Everything outside the app (providers, the subscription proxy, the network) is faked."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from alice.app import cliproxy
from alice.app.server import AppServer, AppState
from alice.providers import picker, ranking
from alice.providers.router import Router, pin_key
from tests.conftest import FakeProvider, make_config

LIVE = {"a": {"base_url": "https://a.example/v1", "api_key_env": ""},
        "b": {"base_url": "https://b.example/v1", "api_key_env": ""}}


def _router(roles=None, cache=None, providers=None, **agent) -> Router:
    cfg = make_config(roles or {"brain": ["auto"], "fast": ["auto"], "voice": ["auto"], "vision": ["auto"]},
                      providers=providers or LIVE, **agent)
    fakes = {n: FakeProvider(n, []) for n in cfg.providers()}
    return Router(cfg, provider_factory=lambda pc: fakes[pc.name], sleep=lambda s: None,
                  auto_cache=cache if cache is not None else {})


def _refs(view) -> set[str]:
    return {m["ref"] for p in view for m in p["models"]}


# -- retired models ---------------------------------------------------------------------------------------------


def test_a_model_the_live_catalog_no_longer_lists_leaves_the_list_and_the_role_orders(monkeypatch):
    """The automatic order and its built-in defaults named models the provider had retired (nvidia:z-ai/glm-5.3):
    they showed in the model menu and Settings → Models and were tried first on every message."""
    cache = {"probed_ts": time.time(), "chains": {"brain": ["a:gone", "a:kept"], "fast": ["a:kept"]},
             "results": {"a:gone": {"ok": True, "quality": 90}, "a:kept": {"ok": True, "quality": 70}}}
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: [{"id": "kept"}, {"id": "new-one"}]
                        if name == "a" else [])
    r = _router(cache=cache)
    r._real_clients = True
    view = r.catalog_view()
    assert "a:gone" not in _refs(view) and {"a:kept", "a:new-one"} <= _refs(view)
    assert r.chain("brain") == ["a:kept"]
    assert all(not row["retired"] for p in view for row in p["models"])


def test_the_measured_catalog_still_counts_once_the_measurement_is_a_week_old(monkeypatch):
    """After a week the measurement's verdicts were dropped entirely, so known-gone models came back. The live
    catalog decides now, whatever the measurement's age."""
    old = time.time() - 9 * 24 * 3600
    cache = {"probed_ts": old, "chains": {"brain": ["a:gone", "a:kept"]},
             "results": {"a:gone": {"ok": True, "quality": 90}, "a:kept": {"ok": True, "quality": 70}},
             "catalog": {"a": ["gone", "kept"]}}
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: [{"id": "models/kept"}] if name == "a" else [])
    r = _router(cache=cache)
    r._real_clients = True
    assert "a:gone" not in _refs(r.catalog_view())
    assert r.chain("brain") == ["a:kept"]


def test_without_any_catalog_nothing_is_called_retired():
    """A provider whose model list is unknown (off, local, never read) keeps every model: guessing would hide working
    ones."""
    cache = {"chains": {"brain": ["a:x"]}, "results": {"a:x": {"ok": True, "quality": 70}}}
    r = _router(cache=cache)
    assert r.retired("a:x") is False
    assert "a:x" in _refs(r.catalog_view())


def test_a_fixed_model_list_is_never_retired():
    """A paid or custom provider with its own model list is the user's word, not a catalog."""
    providers = {**LIVE, "paid": {"base_url": "https://p.example/v1", "api_key_env": "", "auto": False,
                                  "models": ["big-1"]}}
    r = _router(providers=providers, cache={"probed_ts": time.time(), "catalog": {"paid": ["other"]}})
    assert r.retired("paid:big-1") is False
    assert "paid:big-1" in _refs(r.catalog_view())


def test_a_model_that_answered_model_not_found_leaves_the_list():
    cache = {"results": {"a:x": {"ok": True, "quality": 70}, "a:y": {"ok": True, "quality": 60}}}
    r = _router(cache=cache)
    r.dead_models.add("a:x")
    assert _refs(r.catalog_view()) == {"a:y"}


def test_a_proxy_model_the_proxy_no_longer_serves_is_retired(monkeypatch):
    providers = {**LIVE, "cliproxy": {"base_url": "http://127.0.0.1:8317/v1", "api_key_env": "",
                                      "models": ["claude-opus-5"]}}
    r = _router(providers=providers)
    r._real_clients = True
    monkeypatch.setattr(cliproxy, "live_models", lambda: ["claude-opus-5-5"])
    assert r.retired("cliproxy:claude-opus-5") and not r.retired("cliproxy:claude-opus-5-5")
    monkeypatch.setattr(cliproxy, "live_models", lambda: [])  # proxy off: unknown, not retired
    assert not r.retired("cliproxy:claude-opus-5")


def test_a_retired_pick_stays_visible_with_a_warning_and_a_replacement(monkeypatch):
    """A model picked by hand that the provider retired is not silently dropped from the page: it shows, marked, and
    the page names what to use instead (the newest model of the same family)."""
    cache = {"probed_ts": time.time(), "chains": {"brain": ["a:other-2"]},
             "results": {"a:other-2": {"ok": True, "quality": 60}}}
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: [
        {"id": "flagship-4"}, {"id": "flagship-5"}, {"id": "other-2"}] if name == "a" else [])
    r = _router(cache=cache)
    r._real_clients = True
    r.role_overrides["brain"] = ["a:flagship-3"]
    r.catalog_view()
    rows = {m["ref"]: m for p in r.catalog_view() for m in p["models"]}
    assert rows["a:flagship-3"]["retired"] and not rows["a:flagship-3"]["ok"]
    assert r.retired_pins() == [{"role": "brain", "ref": "a:flagship-3", "suggest": "a:flagship-5"}]


def test_a_retired_pick_without_a_newer_sibling_suggests_the_roles_automatic_choice(monkeypatch):
    cache = {"probed_ts": time.time(), "chains": {"fast": ["a:small"]}, "results": {"a:small": {"ok": True}}}
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: [{"id": "small"}] if name == "a" else [])
    r = _router(cache=cache)
    r._real_clients = True
    r.catalog_view()
    r.role_overrides["fast"] = ["a:unique-1"]
    assert r.retired_pins() == [{"role": "fast", "ref": "a:unique-1", "suggest": "a:small"}]


def test_the_built_in_default_order_names_no_retired_model():
    assert "nvidia:z-ai/glm-5.3" not in ranking.DEFAULT_AUTO["brain"]


# -- roles ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("model", "tier"), [
    ("cliproxy:gemini-3-pro", 2), ("cliproxy:minimax-m3", 2), ("cliproxy:gemini-3.8-flash-high", 0),
    ("cliproxy:gpt-5.6-mini", 0), ("cliproxy:o4-mini", 0), ("cliproxy:claude-haiku-5-5", 0),
    ("cliproxy:claude-sonnet-5-5", 1), ("cliproxy:claude-opus-5-5", 2), ("cliproxy:gemini-flash-lite-latest", 0),
])
def test_model_size_is_read_from_whole_words(model, tier):
    """"mini" inside "gemini" made Gemini Pro a small model: it led the quick-tasks order and voice sorted it wrong."""
    assert _router()._tier(model) == tier


def test_quick_tasks_get_no_large_gemini_model(monkeypatch):
    providers = {"cliproxy": {"base_url": "http://p", "api_key_env": "", "max_input_tokens": 200000},
                 "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 100000}}
    monkeypatch.setattr(picker, "quality", lambda r: {"cliproxy:gemini-3-pro": 90,
                                                      "cliproxy:gemini-3.8-flash-high": 70}.get(r, 0))
    r = _router(providers=providers, cache={"chains": {"fast": ["a:y"]}})
    r._subscription_models = ["gemini-3-pro", "gemini-3.8-flash-high"]
    fast = r.chain("fast")
    assert "cliproxy:gemini-3-pro" not in fast and fast[0] == "cliproxy:gemini-3.8-flash-high"


def test_every_role_has_a_setting_that_keeps_its_pick():
    assert [pin_key(r) for r in ("brain", "fast", "voice", "vision")] == [
        "pinned_brain", "pinned_fast", "pinned_voice", "pinned_vision"]
    assert pin_key("summary") == ""


def test_forgetting_a_lost_pick_clears_that_roles_setting():
    r = _router()
    r.config.agent["pinned_fast"] = "a:gone"
    r.role_overrides["fast"] = ["a:gone"]
    r._forget_pin("fast", "a:gone")
    assert r.config.agent["pinned_fast"] == ""


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "voice": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def test_a_quick_tasks_pick_is_saved_and_comes_back_after_a_restart(app, workdir):
    """Only the main model's pick was saved: a Fast, Voice or Images pick went back to automatic on restart."""
    state, client = app
    assert client.post("/api/model", json={"role": "fast", "ref": "a:small"}).json()["ok"]
    assert state.cfg.agent["pinned_fast"] == "a:small"
    data = client.get("/api/models/all").json()
    assert data["pins"]["fast"] == "a:small" and data["retired"] == [] and data["refreshing"] is False
    again = AppState(state.cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    try:
        assert again.router.role_overrides["fast"] == ["a:small"]
    finally:
        again.shutdown()
    assert client.post("/api/model", json={"role": "fast", "ref": "reset"}).json()["ok"]
    assert state.cfg.agent["pinned_fast"] == ""


# -- speed ------------------------------------------------------------------------------------------------------


def test_a_stale_catalog_is_served_at_once_and_read_again_in_the_background(monkeypatch):
    """Opening Settings → Models waited on every provider whose 10 minute catalog cache had run out (up to 10 s on a
    slow one). Now the last list answers at once and the fresh one arrives in the background."""
    gate = threading.Event()
    reads: list[str] = []

    def fetch(self, name):
        reads.append(name)
        if len(reads) > 1:
            gate.wait(5)
            return [{"id": "fresh"}]
        return [{"id": "old"}]

    monkeypatch.setattr(Router, "_fetch_catalog", fetch)
    r = _router(providers={"a": LIVE["a"]})
    r._real_clients = True
    assert _refs(r.catalog_view()) == {"a:old"}  # never read: read now (the first open after start)
    at, got = r._catalog_cache["a"]
    r._catalog_cache["a"] = (at - r.CATALOG_TTL - 1, got)
    started = time.monotonic()
    assert _refs(r.catalog_view()) == {"a:old"}
    assert time.monotonic() - started < 1.0 and r.catalogs_refreshing()
    gate.set()
    r.wait_catalogs()
    assert _refs(r.catalog_view()) == {"a:fresh"} and not r.catalogs_refreshing()
    assert reads == ["a", "a"]  # one background read, not one per open


def test_a_stale_proxy_model_list_answers_at_once(monkeypatch, tmp_path):
    """The proxy's model list (2.5 s timeout) and its accounts were read on the request thread when stale."""
    monkeypatch.setattr(cliproxy, "_models_cache", {"at": time.monotonic() - cliproxy.MODELS_TTL - 1,
                                                    "ids": ["kimi-k3"], "owners": {}})
    monkeypatch.setattr(cliproxy, "_ready_cache", {"at": time.monotonic() - cliproxy.READY_TTL - 1,
                                                   "groups": {"kimi": True}, "used": {}})
    gate = threading.Event()
    calls: list[str] = []

    class SlowClient:
        def __init__(self, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, headers=None):
            calls.append(url)
            gate.wait(5)
            return httpx.Response(200, json={"data": [{"id": "kimi-k4"}]}, request=httpx.Request("GET", url))

    (tmp_path / "keys.txt").write_text("api_key=test\n", encoding="utf-8")
    monkeypatch.setattr(cliproxy, "settings", lambda: {"dir": tmp_path, "port": 8317})
    monkeypatch.setattr(cliproxy.httpx, "Client", SlowClient)
    monkeypatch.setattr(cliproxy, "_req", lambda method, path: gate.wait(5) and {"files": []})
    started = time.monotonic()
    assert cliproxy.live_models() == ["kimi-k3"]
    assert cliproxy.groups_ready() == {"kimi": True}
    assert time.monotonic() - started < 1.0
    gate.set()
    end = time.monotonic() + 5
    while (cliproxy._refreshing or cliproxy._models_cache["ids"] != ["kimi-k4"]) and time.monotonic() < end:
        time.sleep(0.01)
    assert cliproxy.live_models() == ["kimi-k4"] and len(calls) == 1


# --- [routing]: a name without a version is the newest one (#1657) ---
def _offers(monkeypatch, router, models):
    monkeypatch.setattr(router, "current_models", lambda p: models.get(p))
    return router


def test_a_name_without_a_version_is_the_newest_the_account_offers(monkeypatch):
    r = _offers(monkeypatch, _router(), {"cliproxy": {"claude-opus-5-5", "claude-opus-5-6", "claude-opus-5-6-20261201",
                                                      "claude-sonnet-5-6"},
                                         "chatgpt": {"gpt-5.6-terra", "gpt-6.1-terra", "gpt-6.1-luna"}})
    assert r.newest("cliproxy:claude-opus") == "cliproxy:claude-opus-5-6"
    assert r.newest("chatgpt:gpt-terra") == "chatgpt:gpt-6.1-terra"
    assert r.newest("cliproxy:claude-opus-5-5") == "cliproxy:claude-opus-5-5"  # the user's own word
    assert r.newest("cliproxy:claude-haiku") is None  # nothing to ask for


def test_the_newest_model_is_not_one_the_user_hid(monkeypatch):
    r = _offers(monkeypatch, _router(hidden_models=["cliproxy:claude-opus-5-6"]),
                {"cliproxy": {"claude-opus-5-5", "claude-opus-5-6"}})
    assert r.newest("cliproxy:claude-opus") == "cliproxy:claude-opus-5-5"


def test_while_the_proxy_is_not_up_the_names_in_the_config_stand_in(monkeypatch):
    r = _offers(monkeypatch, _router(), {})
    r.providers_cfg["cliproxy"] = type("P", (), {"models": ["claude-opus-5-6", "claude-sonnet-5-6"]})()
    assert r.newest("cliproxy:claude-opus") == "cliproxy:claude-opus-5-6"
    assert r.newest("elsewhere:some-model") == "elsewhere:some-model"


def test_a_model_whose_real_name_has_no_version_is_left_alone(monkeypatch):
    r = _offers(monkeypatch, _router(), {"mistral": {"codestral-latest", "codestral-2"}})
    assert r.newest("mistral:codestral-latest") == "mistral:codestral-latest"


def test_the_strong_route_takes_the_newest_by_default(monkeypatch):
    from alice.config import default_config_dict
    from alice.providers import jev_route

    r = _offers(monkeypatch, _router(), {"cliproxy": {"claude-opus-5-5", "claude-opus-5-6", "claude-sonnet-5-6"},
                                         "chatgpt": {"gpt-6.1-terra"}})
    cfg = type("C", (), {"data": default_config_dict()})()
    assert jev_route.tier_chain(r, cfg, "strong")[:2] == ["cliproxy:claude-opus-5-6", "chatgpt:gpt-6.1-terra"]
    monkeypatch.setattr(jev_route, "route", lambda *a, **k: jev_route.Route("strong", "x"))
    assert jev_route.voice_chain(r, cfg, "plan", ["gemini:flash"])[0] == ["cliproxy:claude-sonnet-5-6", "gemini:flash"]


def test_a_config_file_with_the_old_defaults_gets_the_new_ones(tmp_path):
    from alice.config import load_config

    p = tmp_path / "config.toml"
    p.write_text('[routing]\nstrong = ["cliproxy:claude-opus-5-5", "chatgpt:gpt-5.6-terra"]\n'
                 'voice_strong = ["cliproxy:claude-opus-5-5"]\n', encoding="utf-8")
    rc = load_config(p).data["routing"]
    assert rc["strong"] == ["cliproxy:claude-opus", "chatgpt:gpt-terra"]
    assert rc["voice_strong"] == ["cliproxy:claude-opus-5-5"]  # written by the user
