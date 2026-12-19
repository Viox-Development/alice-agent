"""#1263: with the app in the core (the default), the core updates on start and marks the app as open."""

from __future__ import annotations

import os

import pytest

from alice import updater
from tests.conftest import make_config

HOUR = 3600.0


def cfg(**update):
    c = make_config({"brain": ["a:m"]})
    c.data["update"] = update
    return c


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv("ALICE_RESTARTED", raising=False)
    monkeypatch.delenv("ALICE_NO_UPDATE", raising=False)
    monkeypatch.delenv("ALICE_UPDATE_MODE", raising=False)


def test_auto_mode_checks_shortly_after_the_core_starts():
    first = updater.first_core_check(cfg(mode="auto"), now=10_000.0)
    assert first == 10_000.0 - HOUR + updater.STARTUP_DELAY  # the next check is due STARTUP_DELAY after the start
    assert updater.first_core_check(cfg(mode="auto", check_every_minutes=10), now=10_000.0) == \
        10_000.0 - 600 + updater.STARTUP_DELAY


@pytest.mark.parametrize("update", [{"mode": "notify"}, {"mode": "off"}, {"mode": "auto", "startup_check": False}])
def test_no_check_on_start_unless_auto_with_startup_check(update):
    assert updater.first_core_check(cfg(**update), now=10_000.0) == 10_000.0  # one interval later, as before


@pytest.mark.parametrize("var", ["ALICE_RESTARTED", "ALICE_NO_UPDATE"])
def test_a_core_restarted_by_an_update_does_not_check_on_start(monkeypatch, var):
    monkeypatch.setenv(var, "1")
    assert updater.first_core_check(cfg(mode="auto"), now=10_000.0) == 10_000.0


def test_the_core_runs_its_first_check_after_the_startup_delay(tmp_path, monkeypatch):
    import time

    from alice.core.service import Core
    from alice.core.store import Store

    core = Core(cfg(mode="auto"), store=Store(tmp_path / "s.db"), restart=lambda: None)
    try:
        started: list[bool] = []
        monkeypatch.setattr(core, "update_job", lambda: started.append(True))
        now = time.time()
        core._maybe_update(now)
        assert started == []  # not right at start: the start isn't slowed down
        core._maybe_update(now + updater.STARTUP_DELAY + 1)
        core._update_thread.join(5)
        assert started == [True]
    finally:
        core.store.close()


def test_the_in_core_app_marks_itself_and_clears_on_stop():
    from alice.app import host

    host.AppHost._mark_app()
    assert updater._app_pid_path().read_text(encoding="utf-8") == str(os.getpid())
    assert not updater.app_running()  # the core serving the app does the update itself
    h = host.AppHost(make_config({"brain": ["a:m"]}))
    h.stop()
    assert not updater._app_pid_path().exists()


def test_the_in_core_app_leaves_a_standalone_apps_marker(monkeypatch):
    from alice.app import host

    updater._app_pid_path().parent.mkdir(parents=True, exist_ok=True)
    updater._app_pid_path().write_text("424242", encoding="utf-8")
    monkeypatch.setattr(updater, "app_running", lambda: True)  # a standalone app is open
    host.AppHost._mark_app()
    assert updater._app_pid_path().read_text(encoding="utf-8") == "424242"
    host.AppHost(make_config({"brain": ["a:m"]})).stop()
    assert updater._app_pid_path().read_text(encoding="utf-8") == "424242"  # not ours: left alone
