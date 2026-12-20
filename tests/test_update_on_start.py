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


def test_window_open_reflects_owner_process_state(monkeypatch):
    from alice.app import host

    assert not host.window_open()
    owner = host.WindowOwner(host.AppHost(make_config({"brain": ["a:m"]})))
    monkeypatch.setattr(host, "OWNER", owner)
    assert not host.window_open()

    rc: list[int | None] = [None]
    owner.proc = type("Proc", (), {"poll": lambda self: rc[0]})()
    assert host.window_open()
    rc[0] = 0
    assert not host.window_open()


def test_core_does_not_pull_update_while_child_window_is_open(tmp_path, monkeypatch):
    from alice.app import host
    from alice.core.service import Core
    from alice.core.store import Store

    owner = host.WindowOwner(host.AppHost(make_config({"brain": ["a:m"]})))
    rc: list[int | None] = [None]
    owner.proc = type("Proc", (), {"poll": lambda self: rc[0]})()
    monkeypatch.setattr(host, "OWNER", owner)

    pulled = []
    monkeypatch.setattr(updater, "app_running", lambda: False)
    monkeypatch.setattr(updater, "check", lambda *_a, **_k: updater.UpdateInfo(
        local="a" * 40, remote="b" * 40))
    monkeypatch.setattr(updater, "prepare", lambda info, *_a, **_k: info)
    monkeypatch.setattr(updater, "apply_update", lambda *_a, **_k: (pulled.append(True) or True, "ok"))

    core = Core(cfg(mode="auto"), store=Store(tmp_path / "s.db"), restart=lambda: None)
    try:
        core.update_job()
        assert pulled == []
        assert not core.restart_pending

        rc[0] = 0  # user closed the window
        core.update_job()
        assert pulled == [True]
        assert core.restart_pending
    finally:
        core.store.close()


def test_core_waits_for_open_window_to_close_before_restarting(tmp_path, monkeypatch):
    from alice.app import host
    from alice.core.service import Core
    from alice.core.store import Store

    owner = host.WindowOwner(host.AppHost(make_config({"brain": ["a:m"]})))
    rc: list[int | None] = [None]
    owner.proc = type("Proc", (), {"poll": lambda self: rc[0]})()
    monkeypatch.setattr(host, "OWNER", owner)

    restarts = []
    core = Core(cfg(mode="auto"), store=Store(tmp_path / "s.db"), restart=lambda: restarts.append(True))
    try:
        core.restart_pending = True
        core._maybe_update(0.0)
        assert restarts == []  # window is open: don't replace it behind the user's back

        rc[0] = 0  # window closed
        core._maybe_update(0.0)
        assert restarts == [True]
    finally:
        core.store.close()
