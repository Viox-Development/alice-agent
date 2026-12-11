"""The [agent] sandbox setting is read without regard to case, and an unknown value is logged."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from alice import sandbox


@pytest.fixture(autouse=True)
def fresh_warnings(monkeypatch):
    monkeypatch.setattr(sandbox, "_warned", set(), raising=False)


def ctx(value):
    return SimpleNamespace(config=SimpleNamespace(agent={"sandbox": value}))


@pytest.mark.parametrize("value, expected", [("On", "on"), ("ON", "on"), (" on ", "on"), ("Off", "off"),
                                             ("AUTO", "auto"), ("auto", "auto")])
def test_mode_ignores_case_and_spaces(value, expected):
    assert sandbox.mode(ctx(value)) == expected


def test_on_written_in_capitals_really_boxes_every_command(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    c = SimpleNamespace(config=SimpleNamespace(agent={"sandbox": "On"}), cwd=tmp_path, state={})
    assert sandbox.applies(c, {"command": "ls"})  # before: "On" was read as auto, and a clean turn ran unboxed


def test_unknown_value_falls_back_to_auto_and_is_logged_once(caplog):
    with caplog.at_level(logging.WARNING, logger="alice.sandbox"):
        assert sandbox.mode(ctx("always")) == "auto"
        assert sandbox.mode(ctx("always")) == "auto"
        assert sandbox.mode(ctx(True)) == "auto"
    warnings = [r.getMessage() for r in caplog.records if r.name == "alice.sandbox"]
    assert warnings == ["unknown [agent] sandbox value 'always', using \"auto\" (expected off, auto or on)",
                        "unknown [agent] sandbox value True, using \"auto\" (expected off, auto or on)"]


def test_known_values_and_a_missing_setting_log_nothing(caplog):
    with caplog.at_level(logging.WARNING, logger="alice.sandbox"):
        assert sandbox.mode(ctx("on")) == "on"
        assert sandbox.mode(SimpleNamespace(config=SimpleNamespace(agent={}))) == "auto"
        assert sandbox.mode(SimpleNamespace()) == "auto"
    assert not [r for r in caplog.records if r.name == "alice.sandbox"]
