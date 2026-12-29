"""What a restart reads back: a wait that was lifted stays lifted, and usage counts another process wrote show."""

from __future__ import annotations

import pytest

from alice.config import ProviderConfig
from alice.providers.router import Router, UsageTracker
from tests.conftest import make_config


def _router(path):
    return Router(make_config({"brain": ["a:m"]}), provider_factory=lambda pc: None, usage_path=path)


@pytest.mark.parametrize("lift", [lambda r: r.reopen("a"), lambda r: r._answered("a:m")], ids=["new-key", "answered"])
def test_a_lifted_quota_wait_does_not_come_back_after_a_restart(tmp_path, lift):
    r = _router(tmp_path / "usage.json")
    r._rest("a:m", 7200, "quota")
    assert not _router(tmp_path / "usage.json").available("a:m")[0]
    lift(r)
    assert _router(tmp_path / "usage.json").available("a:m")[0]


def test_usage_shows_what_another_process_counted(tmp_path):
    app, core = UsageTracker(tmp_path / "usage.json"), UsageTracker(tmp_path / "usage.json")
    core.record("a:m", {"prompt_tokens": 5}, ok=True)
    assert app.today()["a:m"]["requests"] == 1
    core.record("a:m", {"prompt_tokens": 5}, ok=True)
    assert app.period(7)["a:m"]["requests"] == 2
    assert app.days(1)[0]["requests"] == 2


def test_two_processes_keep_each_others_waits_and_lifts(tmp_path):
    first = _router(tmp_path / "usage.json")
    first._rest("a:old", 7200, "quota")
    app, core = _router(tmp_path / "usage.json"), _router(tmp_path / "usage.json")
    app._rest("a:app", 7200, "quota")
    core._answered("a:old")
    core._rest("a:core", 7200, "quota")
    app._rest("a:more", 7200, "quota")  # the app still holds a:old: it must not write it back
    later = _router(tmp_path / "usage.json")
    assert later.available("a:old")[0]
    assert not any(later.available(r)[0] for r in ("a:app", "a:core", "a:more"))


def test_two_key_pools_keep_each_others_waits(tmp_path, monkeypatch):
    from alice.providers.keypool import KeyPool
    from alice.providers.openai_compat import ProviderError

    monkeypatch.setenv("REST_TEST_KEY", "k1")
    monkeypatch.setenv("REST_TEST_KEY_2", "k2")
    pc = ProviderConfig(name="a", base_url="https://x", api_key_env="REST_TEST_KEY")
    app, core = (KeyPool(pc, lambda p: None, path=tmp_path / "keys.json") for _ in range(2))
    spent = ProviderError("quota", "used up", retry_after=7200)
    app._penalize(app.keys[0], "m", spent)
    core._penalize(core.keys[1], "m", spent)
    assert KeyPool(pc, lambda p: None, path=tmp_path / "keys.json").order("m") == []


def test_a_short_rest_here_does_not_erase_the_quota_wait_another_process_saved(tmp_path):
    app, core = _router(tmp_path / "usage.json"), _router(tmp_path / "usage.json")
    core._rest("a:m", 7200, "quota")
    app._rest("a:m", 10, "rate_limit")  # the app only met a short limit on it
    app._rest("a:other", 7200, "quota")  # and saves for another model
    assert not _router(tmp_path / "usage.json").available("a:m")[0]
