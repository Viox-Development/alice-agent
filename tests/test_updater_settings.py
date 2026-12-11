"""A hand-edited [update] section or a damaged update.json must not stop ALICE at startup."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from alice import updater


class Cfg:
    def __init__(self, data):
        self.data = data


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv("ALICE_UPDATE_MODE", raising=False)
    monkeypatch.delenv("ALICE_UPDATE_CHANNEL", raising=False)


def test_update_section_that_is_not_a_table_uses_defaults():
    for section in ("off", ["auto"], 5):
        assert updater.settings(Cfg({"update": section})) == updater.settings()


def test_config_without_dict_data_uses_defaults():
    assert updater.settings(Cfg(["x"]))["mode"] == "auto"


@pytest.mark.parametrize("bad", ["abc", "60m", None, [], True, -5, 0, math.nan, math.inf])
def test_bad_numbers_fall_back_to_defaults(bad):
    s = updater.settings(Cfg({"update": {"check_every_minutes": bad, "startup_timeout": bad}}))
    assert s["check_every_minutes"] == updater.DEFAULTS["check_every_minutes"]
    assert s["startup_timeout"] == updater.DEFAULTS["startup_timeout"]


def test_numbers_written_as_strings_are_read():
    s = updater.settings(Cfg({"update": {"check_every_minutes": "30", "startup_timeout": 4.5}}))
    assert s["check_every_minutes"] == 30 and s["startup_timeout"] == 4.5


def test_due_does_not_raise_on_bad_interval():
    assert updater.due(Cfg({"update": {"check_every_minutes": "abc"}})) is True


def test_startup_does_not_raise_on_bad_timeout(monkeypatch):
    seen = []
    monkeypatch.delenv("ALICE_NO_UPDATE", raising=False)
    monkeypatch.delenv("ALICE_RESTARTED", raising=False)
    monkeypatch.setattr(
        updater,
        "check",
        lambda cfg, timeout=None, details=True: seen.append(timeout) or updater.UpdateInfo(error="yok"),
    )
    updater.startup_update(Cfg({"update": {"mode": "auto", "startup_timeout": "x"}}))
    assert seen == [updater.DEFAULTS["startup_timeout"]]


@pytest.mark.parametrize(
    ("written", "mode"),
    [("OFF", "off"), (" Notify ", "notify"), ("auto", "auto"), ("of", "notify"), (None, "notify"), (3, "notify")],
)
def test_mode_is_case_insensitive_and_unknown_never_pulls(written, mode):
    assert updater.settings(Cfg({"update": {"mode": written}}))["mode"] == mode


def test_unknown_mode_does_not_update_at_startup(monkeypatch):
    monkeypatch.setattr(updater, "check", lambda *a, **k: pytest.fail("bilinmeyen modda açılışta çekilmemeli"))
    assert updater.startup_update(Cfg({"update": {"mode": "otomatik"}})) is None


def test_off_in_capitals_turns_periodic_check_off():
    assert updater.due(Cfg({"update": {"mode": "OFF"}})) is False


@pytest.mark.parametrize(
    ("written", "want"),
    [
        ("false", False),
        ("No", False),
        (0, False),
        ("true", True),
        (1, True),
        (False, False),
        ("belki", True),
        (None, True),
    ],
)
def test_flags_written_as_strings(written, want):
    assert updater.settings(Cfg({"update": {"require_green_ci": written}}))["require_green_ci"] is want


def test_quoted_false_skips_startup_check(monkeypatch):
    monkeypatch.setattr(updater, "check", lambda *a, **k: pytest.fail("startup_check kapalıyken bakılmamalı"))
    assert updater.startup_update(Cfg({"update": {"mode": "auto", "startup_check": "false"}})) is None


def test_channel_and_branch_cleanup():
    s = updater.settings(Cfg({"update": {"channel": "MAIN", "branch": "  "}}))
    assert s["channel"] == "main" and s["branch"] == "main"
    assert updater.settings(Cfg({"update": {"channel": "nightly"}}))["channel"] == "stable"


def test_environment_still_wins(monkeypatch):
    monkeypatch.setenv("ALICE_UPDATE_MODE", "off")
    assert updater.settings(Cfg({"update": {"mode": "auto"}}))["mode"] == "off"


def test_damaged_state_numbers_do_not_raise(monkeypatch):
    updater.write_state(
        last_check="dün",
        last_update="abc",
        bad_boots="x",
        pending_health="new",
        rollback={"from": "b", "ts": "?"},
        git_install_tried=[1],
    )
    assert updater.due() is True
    assert updater.consume_announcement("app") is None  # an unreadable date counts as old
    assert updater.consume_rollback("app") is None
    monkeypatch.setattr(updater, "local_commit", lambda repo: "new")
    assert updater.boot_check(Path(".")) == ""
    assert updater.read_state()["bad_boots"] == 1
