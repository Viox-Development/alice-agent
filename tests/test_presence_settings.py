"""A hand-edited [greeting] section must not break the greeter on every core turn."""

from __future__ import annotations

import json
import math
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice import presence
from alice.presence import Greeter


def cfg(greeting):
    return SimpleNamespace(data={"greeting": greeting})


def back_after_absence(greeting, hour=15):
    """A greeter that sees the user come back after 2.5 hours, with nothing started in the background."""
    g = Greeter(cfg(greeting), lambda n: True, idle=lambda: 0.0, clock=lambda: datetime(2026, 10, 22, hour))
    g._started = True
    g.away_since = presence.time.time() - 9000
    return g


@pytest.fixture(autouse=True)
def no_threads(monkeypatch):
    starts = []
    monkeypatch.setattr(presence.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: starts.append(kw)))
    return starts


@pytest.mark.parametrize("section", ["off", ["x"], 3])
def test_greeting_section_that_is_not_a_table_uses_defaults(section):
    assert presence.settings(cfg(section)) == presence.settings(None)


def test_config_data_that_is_not_a_dict_uses_defaults():
    assert presence.settings(SimpleNamespace(data=["x"]))["away_minutes"] == 90


@pytest.mark.parametrize("bad", ["90m", "", None, [], True, -5, math.nan, math.inf])
def test_bad_numbers_fall_back_to_defaults(bad):
    s = presence.settings(cfg({"away_minutes": bad, "min_gap_hours": bad, "morning_until": bad}))
    assert (s["away_minutes"], s["min_gap_hours"], s["morning_until"]) == (90, 3, 13)


def test_numbers_as_strings_and_limits():
    s = presence.settings(cfg({"away_minutes": "45", "min_gap_hours": 0, "morning_until": "11"}))
    assert (s["away_minutes"], s["min_gap_hours"], s["morning_until"]) == (45, 0, 11)
    assert presence.settings(cfg({"away_minutes": 0}))["away_minutes"] == 90  # 0 would never see a return
    assert presence.settings(cfg({"morning_until": 30}))["morning_until"] == 13
    assert presence.settings(cfg({"morning_until": "13:00"}))["morning_until"] == 13
    assert presence.settings(cfg({"away_minutes": 1.5}))["away_minutes"] == 1.5


@pytest.mark.parametrize(
    "greeting", [{"away_minutes": "90m"}, {"min_gap_hours": "3h"}, {"morning_until": "13:00"}, "off"]
)
def test_tick_does_not_raise_on_bad_values(greeting, no_threads):
    g = back_after_absence(greeting)
    assert g.tick() is True and len(no_threads) == 1


@pytest.mark.parametrize(
    ("written", "on"), [("false", False), ("Off", False), (0, False), ("true", True), ("evet?", True), (None, True)]
)
def test_enabled_written_as_text(written, on):
    assert presence.settings(cfg({"enabled": written}))["enabled"] is on


def test_quoted_false_turns_greeting_off(no_threads):
    g = back_after_absence({"enabled": "false", "quiet_hours": ""})
    assert g.tick() is False and no_threads == []


@pytest.mark.parametrize(
    ("written", "want"),
    [("", ""), (False, ""), ([], ""), (["00:30-07:00"], "00:30-07:00"), ("22:00-08:00", "22:00-08:00")],
)
def test_quiet_hours_cleanup(written, want):
    assert presence.settings(cfg({"quiet_hours": written}))["quiet_hours"] == want


def test_doctor_still_shows_whole_minutes():
    assert str(presence.settings(None)["away_minutes"]) == "90"


@pytest.mark.parametrize("body", [[1, 2], {"pending": "metin"}, {"pending": None}, "123"])
def test_odd_health_file_keeps_the_rest_of_the_morning(monkeypatch, tmp_path, body):
    import alice.extras.brief as brief
    import alice.health_report as health_report

    path = tmp_path / "health.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr(health_report, "state_path", lambda: path)
    monkeypatch.setattr(brief, "weather", lambda city, auto=False: "Ankara: karlı")
    monkeypatch.setattr(brief, "gather", lambda b, now=None, weather_fn=None: {"left_from_yesterday": ["fatura"]})
    out = presence.morning_info(None, datetime(2026, 10, 22, 8))
    assert out == {"weather": "Ankara: karlı", "notes": ["fatura"]}


def test_health_body_is_text(monkeypatch, tmp_path):
    import alice.extras.brief as brief
    import alice.health_report as health_report

    path = tmp_path / "health.json"
    path.write_text(json.dumps({"pending": {"body": 42}}), encoding="utf-8")
    monkeypatch.setattr(health_report, "state_path", lambda: path)
    monkeypatch.setattr(brief, "weather", lambda city, auto=False: "")
    monkeypatch.setattr(brief, "gather", lambda b, now=None, weather_fn=None: {})
    assert presence.morning_info(None, datetime(2026, 10, 22, 8))["health"] == "42"
