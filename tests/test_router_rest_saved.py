"""What a restart reads back: a wait that was lifted stays lifted, and usage counts another process wrote show."""

from __future__ import annotations

import pytest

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
