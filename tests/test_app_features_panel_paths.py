"""Edge paths of the first-run wizard and Settings → Features panel (alice/app/features_panel.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import features
from alice.app import cliproxy
from alice.app.features_panel import FeaturesPanel
from alice.providers import chatgpt
from tests.conftest import make_config


def _panel(monkeypatch, set_key=None, providers=None):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    pcs = providers if providers is not None else {
        "gemini": SimpleNamespace(api_key_env="GEMINI_API_KEY", enabled=False, needs_key=True, api_key="")}
    state = SimpleNamespace(cfg=cfg, router=SimpleNamespace(providers_cfg=pcs), system=None,
                            set_key=set_key or (lambda k, v: {"ok": True}))
    monkeypatch.setattr("alice.config.set_config_value", lambda *a: None)
    return FeaturesPanel(state)


def _no_subscriptions(monkeypatch, logged_in=lambda: False):
    monkeypatch.setattr(chatgpt, "logged_in", logged_in)
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": False})


def test_an_enabled_provider_with_a_key_is_a_model(monkeypatch):
    pcs = {"gemini": SimpleNamespace(api_key_env="GEMINI_API_KEY", enabled=True, needs_key=True, api_key="k")}
    _no_subscriptions(monkeypatch)
    assert _panel(monkeypatch, providers=pcs).has_model() is True


@pytest.mark.parametrize("enabled, needs_key, api_key", [(False, True, "k"), (True, False, "k"), (True, True, "")])
def test_a_provider_that_is_off_keyless_or_without_a_key_is_not(monkeypatch, enabled, needs_key, api_key):
    pcs = {"g": SimpleNamespace(api_key_env="GEMINI_API_KEY", enabled=enabled, needs_key=needs_key, api_key=api_key)}
    _no_subscriptions(monkeypatch)
    assert _panel(monkeypatch, providers=pcs).has_model() is False


def test_a_chatgpt_sign_in_is_a_model(monkeypatch):
    def proxy_must_not_be_asked():
        raise AssertionError("the proxy is only checked when ChatGPT is not signed in")

    monkeypatch.setattr(chatgpt, "logged_in", lambda: True)
    monkeypatch.setattr(cliproxy, "settings", proxy_must_not_be_asked)
    assert _panel(monkeypatch).has_model() is True


def test_a_broken_chatgpt_check_falls_through_to_the_proxy(monkeypatch):
    def broken():
        raise OSError("token file unreadable")

    monkeypatch.setattr(chatgpt, "logged_in", broken)
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": True})
    monkeypatch.setattr(cliproxy, "groups_ready", lambda: {"claude": True})
    assert _panel(monkeypatch).has_model() is True


def test_a_broken_proxy_check_means_no_model(monkeypatch):
    def broken():
        raise RuntimeError("proxy not running")

    monkeypatch.setattr(chatgpt, "logged_in", lambda: False)
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": True})
    monkeypatch.setattr(cliproxy, "groups_ready", broken)
    assert _panel(monkeypatch).has_model() is False


def test_keys_skip_providers_and_catalog_entries_that_are_missing(monkeypatch):
    pcs = {"groq": SimpleNamespace(api_key_env="GROQ_API_KEY", api_key="saved"),
           "local": SimpleNamespace(api_key_env="", api_key=""),
           "other": SimpleNamespace(api_key_env="SOME_OTHER_KEY", api_key="")}
    monkeypatch.setattr("alice.config.env_catalog",
                        lambda: [{"key": "GROQ_API_KEY", "label": "", "url": ""}, {"key": "GEMINI_API_KEY"}])
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    keys = _panel(monkeypatch, providers=pcs)._keys()
    # GEMINI is in the catalog but no provider uses it; the label falls back to the provider's name
    assert keys == [{"key": "GROQ_API_KEY", "provider": "groq", "label": "groq", "url": "", "set": True}]


def test_a_key_from_the_environment_counts_as_set(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "  abc  ")
    assert [k["set"] for k in _panel(monkeypatch)._keys()] == [True]
    monkeypatch.setenv("GEMINI_API_KEY", "   ")
    assert [k["set"] for k in _panel(monkeypatch)._keys()] == [False]


def test_key_action_needs_a_value(monkeypatch):
    p = _panel(monkeypatch)
    assert p.action("key", {"key": "GEMINI_API_KEY", "value": "   "}) == {
        "ok": False, "error": "unknown key or empty value"}


def test_key_action_returns_the_save_error_and_tests_nothing(monkeypatch):
    p = _panel(monkeypatch, set_key=lambda k, v: {"ok": False, "error": "could not write .env"})
    monkeypatch.setattr(p, "_test", lambda key: pytest.fail("no test after a failed save"))
    assert p.action("key", {"key": "GEMINI_API_KEY", "value": "abc"}) == {"ok": False, "error": "could not write .env"}


def test_key_test_of_a_key_no_provider_uses(monkeypatch):
    p = _panel(monkeypatch)
    assert p.action("key_test", {"key": "GROQ_API_KEY"}) == {"ok": False, "error": "no provider uses GROQ_API_KEY"}
    assert p.action("key_test", {}) == {"ok": False, "error": "no provider uses "}
    assert p.key_test.view()["state"] == "idle"


def test_key_test_when_the_probe_finds_nothing(monkeypatch):
    p = _panel(monkeypatch)
    monkeypatch.setattr("alice.doctor.probe_providers", lambda cfg, emit=None, only=None, **kw: [])
    assert p.action("key_test", {"key": "GEMINI_API_KEY"})["ok"]
    p.key_test._thread.join(5)
    assert p.key_test.view()["result"] == {"key": "GEMINI_API_KEY", "provider": "gemini", "status": "fail",
                                           "detail": "provider not found", "model": ""}


@pytest.mark.parametrize("action", ["install", "apply"])
def test_install_keeps_only_known_features_and_reads_autostart(monkeypatch, action):
    p = _panel(monkeypatch)
    seen = []
    monkeypatch.setattr(p.installer, "start", lambda ids, opts, remove: seen.append((ids, opts, remove)) or {"ok": True})
    known = sorted(features.BY_ID)[:2]
    assert p.action(action, {"ids": [known[0], "no-such-feature"], "remove": [known[1], 7]})["ok"]
    assert p.action(action, {"autostart": False})["ok"]
    assert p.action(action, {"ids": None, "autostart": 0})["ok"]
    assert seen == [([known[0]], {"autostart": True}, [known[1]]),
                    ([], {"autostart": False}, []),
                    ([], {"autostart": True}, [])]  # only an explicit False turns autostart off
