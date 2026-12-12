"""alice/core/store.py: the time parser, model-facing lines, mode spans and the event queries."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from alice.core.store import MODE_KEY, Event, Stats, Store, parse_time

NOW = datetime(2026, 10, 8, 15, 30).timestamp()
MIDNIGHT = datetime(2026, 10, 8).timestamp()


@pytest.mark.parametrize("value, expected", [
    ("15m", NOW - 900), ("15 dk", NOW - 900), ("2h", NOW - 7200), ("2sa", NOW - 7200), ("1.5d", NOW - 1.5 * 86400),
    ("3g", NOW - 3 * 86400), ("1w", NOW - 604800), ("2hf", NOW - 2 * 604800), ("30s", NOW - 30), ("10SN", NOW - 10),
    ("today", MIDNIGHT), ("Bugün", MIDNIGHT), ("yesterday", MIDNIGHT - 86400), ("dün", MIDNIGHT - 86400),
    ("now", NOW), ("şimdi", NOW), ("1700000000", 1700000000.0),
    ("2026-10-08T20:00", datetime(2026, 10, 8, 20).timestamp()),
])
def test_parse_time_understands_relative_named_iso_and_epoch(value, expected):
    assert parse_time(value, now=NOW) == pytest.approx(expected)


def test_parse_time_passes_numbers_and_empty_values_through():
    assert parse_time(None) is None and parse_time("") is None
    assert parse_time(1700000000) == 1700000000.0 and parse_time(12.5) == 12.5
    assert abs(parse_time("now") - datetime.now().timestamp()) < 5  # now defaults to the clock


@pytest.mark.parametrize("bad", ["tomorrow-ish", "5 years", "-", "2026-13-40"])
def test_parse_time_explains_what_it_did_not_understand(bad):
    with pytest.raises(ValueError, match="could not understand the time"):
        parse_time(bad, now=NOW)


def test_stats_line_is_plain_english_with_peak_time_and_step_total():
    assert Stats("pc.gpu.temp", 0, None, None, None, None).line() == "pc.gpu.temp: no data"
    line = Stats("pc.gpu.temp", 3, 40.0, 70.0, 55.0, 50.0, NOW).line()
    assert line == "pc.gpu.temp: avg 55.0, min 40.0, max 70.0 (08.10 15:30), last 50.0 (3 measurements)"
    steps = Stats("watch.steps", 2, 100.0, 900.0, 500.0, 900.0, None, 1000.0).line()
    assert steps.endswith("(2 measurements, total 1000)") and "(08.10" not in steps  # no peak time without max_ts
    assert "total" not in Stats("pc.cpu.temp", 1, 1.0, 1.0, 1.0, 1.0, None, 1.0).line()  # totals only for steps


def test_event_line_is_english_for_the_model_and_marks_muted_events():
    ev = Event(1, NOW, "alert", "GPU hot", "92 °C", "warn", "pc", True)
    assert ev.line() == "08.10 15:30 alert/warn GPU hot: 92 °C"
    muted = Event(2, NOW, "notify", "Mail", "", "info", "", False)
    assert muted.line() == "08.10 15:30 notify/info [muted] Mail"  # was the Turkish "[susturuldu]"


def test_store_on_disk_creates_its_folder_and_closes_as_a_context_manager(tmp_path):
    path = tmp_path / "deep" / "core.db"
    with Store(path) as st:
        st.add("pc.cpu.temp", 50, ts=NOW)
    assert path.is_file()
    with Store(path) as st:  # a second process/session reads what the first wrote
        assert st.last("pc.cpu.temp") == (NOW, 50.0, None)
    with pytest.raises(sqlite3.ProgrammingError):
        st.keys()  # closed


def test_default_path_is_core_db_under_alice_home(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    with Store() as st:
        assert st.path == tmp_path / "core.db"


def test_store_survives_an_sqlite_without_wal_trimming(monkeypatch):
    real = sqlite3.connect

    class NoWal:
        def __init__(self, *a, **k):
            self._db = real(*a, **k)

        def __getattr__(self, name):
            return getattr(self._db, name)

        def execute(self, sql, *args):
            if sql.startswith("PRAGMA"):
                raise sqlite3.DatabaseError("not supported")
            return self._db.execute(sql, *args)

    monkeypatch.setattr(sqlite3, "connect", NoWal)
    st = Store(":memory:")
    st.add("k", 1.0, ts=NOW)
    assert st.series("k") == [(NOW, 1.0)]


def test_last_keys_texts_and_series_windows():
    st = Store(":memory:")
    assert st.last("pc.cpu.temp") is None and st.keys() == []
    st.add_many([("pc.cpu.temp", 40, None), ("pc.gpu.temp", 60, None), ("dcs.unit", None, "F-16C")], ts=NOW - 100)
    st.add("pc.cpu.temp", 45, ts=NOW)
    assert st.last("pc.cpu.temp") == (NOW, 45.0, None)
    assert st.keys() == ["dcs.unit", "pc.cpu.temp", "pc.gpu.temp"]
    assert st.keys("pc.*") == ["pc.cpu.temp", "pc.gpu.temp"]
    assert st.keys("pc.*", since=NOW - 10) == ["pc.cpu.temp"]
    assert st.series("pc.cpu.temp", since=NOW - 10) == [(NOW, 45.0)]
    assert st.series("pc.cpu.temp", until=NOW - 10) == [(NOW - 100, 40.0)]
    assert st.series("dcs.unit") == []  # text-only rows are not numbers
    assert st.texts("dcs.unit") == [(NOW - 100, "F-16C")] and st.texts("dcs.unit", since=NOW - 10) == []


def test_mode_spans_open_close_and_clip_to_the_window():
    st = Store(":memory:")
    for ts, mode in ((100, "normal"), (200, "flight"), (300, "normal"), (400, "flight"), (450, "flight"),
                     (500, "game"), (600, "flight")):
        st.add(MODE_KEY, text=mode, ts=ts)
    assert st.mode_spans("flight", until=700) == [(200, 300), (400, 500), (600, 700)]
    assert st.mode_spans("flight", since=250, until=700) == [(250, 300), (400, 500), (600, 700)]
    assert st.mode_spans("flight", since=550, until=700) == [(600, 700)]  # spans ending before since are dropped
    assert st.mode_spans("flight", until=450) == [(200, 300), (400, 450)]  # still on at `until`
    assert st.mode_spans("game", until=1000) == [(500, 600)]
    assert st.mode_spans("work", until=1000) == []
    assert st.mode_spans("flight")[-1][1] > 1e9  # an open span runs to the clock


def test_series_and_stats_in_one_mode_only():
    st = Store(":memory:")
    st.add(MODE_KEY, text="normal", ts=0)
    st.add(MODE_KEY, text="flight", ts=100)
    st.add(MODE_KEY, text="normal", ts=200)
    for ts, v in ((50, 40), (150, 80), (199, 90), (250, 45)):
        st.add("pc.gpu.temp", v, ts=ts)
    assert st.series("pc.gpu.temp", until=300, mode="flight") == [(150, 80.0), (199, 90.0)]
    s = st.stats("pc.gpu.temp", until=300, mode="flight")
    assert (s.count, s.min, s.max, s.avg, s.last, s.max_ts, s.total) == (2, 80, 90, 85, 90, 199, 170)
    assert st.stats("pc.gpu.temp", until=300, mode="game").count == 0


def test_events_by_kind_newest_first_and_after_an_id():
    st = Store(":memory:")
    assert st.last_event_id() == 0 and st.events() == [] and st.events_after(0) == []
    a = st.add_event("alert", "GPU hot", "92 °C", severity="warn", topic="pc", ts=NOW - 30)
    b = st.add_event("notify", "Mail", delivered=False, ts=NOW - 20)
    c = st.add_event("alert", "Disk full", ts=NOW - 10)
    assert (a, b, c) == (1, 2, 3) and st.last_event_id() == 3
    assert [e.title for e in st.events()] == ["Disk full", "Mail", "GPU hot"]
    assert [e.title for e in st.events(kind="alert")] == ["Disk full", "GPU hot"]
    assert [e.title for e in st.events(since=NOW - 15)] == ["Disk full"]
    assert [e.title for e in st.events(limit=1)] == ["Disk full"]
    after = st.events_after(a)
    assert [e.id for e in after] == [2, 3] and after[0].delivered is False and after[1].delivered is True
    assert [e.id for e in st.events_after(0, limit=2)] == [1, 2]
    first = st.events_after(0)[0]
    assert (first.body, first.severity, first.topic) == ("92 °C", "warn", "pc")


def test_add_event_uses_the_clock_by_default():
    st = Store(":memory:")
    st.add_event("alert", "x")
    assert abs(st.events()[0].ts - datetime.now().timestamp()) < 5


def test_prune_drops_old_samples_and_events_then_thins():
    st = Store(":memory:")
    day = 86400.0
    now = 100 * day
    st.add("pc.cpu.temp", 1, ts=now - 40 * day)
    st.add("pc.cpu.temp", 2, ts=now - 1)
    st.add_event("alert", "old", ts=now - 40 * day)
    st.add_event("alert", "new", ts=now - 1)
    assert st.prune(30, now=now) == 1
    assert st.series("pc.cpu.temp") == [(now - 1, 2.0)]
    assert [e.title for e in st.events()] == ["new"]


def test_thin_on_an_empty_store_does_nothing():
    st = Store(":memory:")
    assert st.thin(100 * 86400.0) == 0
    assert st.thin() == 0


def test_thin_works_through_a_long_backlog_a_few_days_per_call():
    st = Store(":memory:")
    day = 86400.0
    now = 100 * day
    for d in range(10, 2, -1):  # one minute with two samples on each of days -10 .. -3
        st.add("k", 1.0, ts=now - d * day)
        st.add("k", 3.0, ts=now - d * day + 1)
    removed = [st.thin(now) for _ in range(4)]
    assert sum(removed) == 8 and removed[0] > 0 and removed[-1] == 0
    assert [v for _, v in st.series("k")] == [2.0] * 8
