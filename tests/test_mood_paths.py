"""Mood paths the older tests leave out: an unreadable or messy voice log, the in-between scores, an old heart rate,
and reading the flight history when the caller passes none."""

from __future__ import annotations

from datetime import datetime

from alice import mood
from alice.sims import flight

NOW = 1764400000.0  # a real 2026 timestamp: Windows strptime().timestamp() cannot go near the epoch


def stamp(ago: float) -> str:
    return datetime.fromtimestamp(NOW - ago).strftime("%Y-%m-%d %H:%M:%S")


class Store:
    def __init__(self, row):
        self.row = row

    def last(self, key):
        assert key == "watch.hr"
        return self.row


def test_heard_lines_of_a_missing_log_is_empty(tmp_path):
    assert mood.heard_lines(tmp_path / "nope.log", NOW - mood.WINDOW) == []
    assert mood.heard_lines(tmp_path, NOW - mood.WINDOW) == []  # a folder cannot be read as a log


def test_heard_lines_keeps_recent_speech_in_both_marker_languages(tmp_path):
    log = tmp_path / "voice.log"
    log.write_text("\n".join([
        "garbage without a timestamp heard: amk",
        f"{stamp(mood.WINDOW + 60)} heard: too old amk",
        f"{stamp(120)} [voice] duyulan: eski kayıt | score 0.9",
        f"{stamp(90)} [voice] heard: new line | score 0.8",
        f"{stamp(60)} [voice]: no wake, siktir",
        f"{stamp(30)} [voice] something else entirely",
    ]) + "\n", encoding="utf-8")
    assert mood.heard_lines(log, NOW - mood.WINDOW) == [" eski kayıt ", " new line ", " no wake, siktir"]


def test_two_quick_drops_or_one_swear_alone_stay_calm_but_together_are_tense():
    drops = [{"end_wall": NOW - 60, "duration_s": 50.0, "touchdown_vv_ms": None},
             {"end_wall": NOW - 200, "duration_s": 90.0, "touchdown_vv_ms": None}]
    assert mood.read(drops, [], None, NOW).level == "sakin"
    assert mood.read([], ["of be yine"], None, NOW).level == "sakin"
    m = mood.read(drops, ["of be yine"], None, NOW)
    assert (m.level, m.quick_deaths, m.swears, m.reasons) == ("gergin", 2, 1, [])


def test_landings_long_flights_and_old_flights_are_not_quick_drops():
    flights = [{"end_wall": NOW - 60, "duration_s": 30.0, "touchdown_vv_ms": -1.2},  # landed
               {"end_wall": NOW - 60, "duration_s": 600.0, "touchdown_vv_ms": None},  # long flight
               {"end_wall": NOW - mood.WINDOW - 1, "duration_s": 30.0, "touchdown_vv_ms": None},  # too old
               {"duration_s": 30.0, "touchdown_vv_ms": None}]  # no end time
    assert mood.read(flights, [], None, NOW).quick_deaths == 0


def test_casual_words_are_not_counted_as_anger():
    assert mood.read([], ["lan bu saçma ne biçim harita"], None, NOW).swears == 0


def test_a_heart_rate_older_than_two_minutes_is_ignored(tmp_path):
    log = tmp_path / "voice.log"
    log.write_text("", encoding="utf-8")
    assert mood.current(Store((NOW - 300, "140")), now=NOW, flights=[], voice_log=log).hr is None
    assert mood.current(Store((NOW - 30, "")), now=NOW, flights=[], voice_log=log).hr is None
    assert mood.current(Store((NOW - 30, "140")), now=NOW, flights=[], voice_log=log).hr == 140.0
    assert mood.current(None, now=NOW, flights=[], voice_log=log).hr is None


def test_current_reads_the_flight_history_and_the_voice_log_from_alice_home(monkeypatch):
    from alice.config import alice_home

    asked = []

    def history(limit=80):
        asked.append(limit)
        return [{"end_wall": NOW - 60 * i, "duration_s": 40.0, "touchdown_vv_ms": None} for i in range(3)]

    monkeypatch.setattr(flight, "load_history", history)
    alice_home().mkdir(parents=True, exist_ok=True)
    (alice_home() / "voice.log").write_text(f"{stamp(30)} heard: amk amk aq\n", encoding="utf-8")
    m = mood.current(Store(None), now=NOW)
    assert asked == [30]
    assert (m.level, m.quick_deaths, m.swears) == ("tilt", 3, 3)
    assert m.reasons == ["3 uçuş üst üste çabuk bitti", "sesin gergin"]
