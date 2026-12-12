"""alice/now.py: broken flight files, status lines, the voice cache refresh and anticipation hooks."""

from __future__ import annotations

from datetime import datetime

import pytest

from alice import now as nowmod
from alice.now import Anticipator, Snapshot, describe, line, predict_next, snapshot


def ts(day: int, hour: int, minute: int = 0) -> float:
    return datetime(2026, 10, day, hour, minute).timestamp()


class Store:
    def __init__(self, last=None, series=None):
        self._last = last or {}
        self._series = series or {}
        self.added = []

    def last(self, key):
        return self._last.get(key)

    def series(self, key, since=None, until=None, mode=None):
        return [(t, v) for t, v in self._series.get(key, []) if t >= (since or 0)]

    def events(self, since=None, kind=None, limit=50):
        return []

    def add_event(self, *a, **k):
        self.added.append(a)


def test_predict_next_rolls_to_tomorrow():
    starts = [ts(d, 21) for d in range(1, 8)]
    assert datetime.fromtimestamp(predict_next(starts, ts(9, 22))).strftime("%d %H:%M") == "10 21:00"


@pytest.mark.parametrize("bad", [
    {"start_wall": "dün", "duration_s": 300},
    {"start_wall": True, "duration_s": 300},
    {"start_wall": -5, "duration_s": 300},
    {"start_wall": 1_790_000_000, "duration_s": "uzun"},
    {"start_wall": 1_790_000_000, "duration_s": float("inf")},
    {"start_wall": 1_790_000_000, "duration_s": None},
    ["liste"],
])
def test_snapshot_skips_broken_flights(bad):
    now = ts(20, 22)
    good = [{"start_wall": str(now - 3600 + i * 600), "duration_s": 150, "end_wall": "x"} for i in range(3)]
    s = snapshot(Store(), now, flights=good + [bad], state={})
    assert s.flights_today == 3 and s.avg_min_today == pytest.approx(2.5)


def test_line_and_describe_cover_all_parts():
    s = Snapshot(at=0, mode="oyun", in_game=True, flights_today=3, avg_min_today=2.5, avg_min_usual=4.0,
                 recent=5, shot_from_six=3, hr=95, next_game=ts(1, 21), advice=["dinlen"])
    text = line(s)
    assert "in War Thunder" in text and "3 flights today, avg 2.5 min" in text and "heart rate 95" in text
    full = describe(s)
    assert "usually last 4.0 minutes" in full and "21:00" in full and full.endswith("dinlen")
    assert describe(Snapshot(at=0)) == "Nothing notable right now."


def test_refresh_without_core_store_and_with_ready_answers(monkeypatch):
    class Broken:
        def __enter__(self):
            raise RuntimeError("no db")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("alice.core.store.Store", Broken)
    monkeypatch.setattr("alice.anticipate.ready_line", lambda: "hava 12 derece")
    nowmod._refresh(1.0)
    assert nowmod._cache["line"] == "ready answers: hava 12 derece"

    def boom():
        raise OSError("state")

    monkeypatch.setattr("alice.anticipate.ready_line", boom)
    nowmod._refresh(2.0)
    assert nowmod._cache["line"] == "" and nowmod._cache["busy"] is False


def test_anticipation_hook_error_does_not_stop_others():
    ran = []

    def broken():
        raise RuntimeError("ses yok")

    times = []
    for day in range(1, 8):
        times += [ts(day, 21) + i * 15 for i in range(40)]
    store = Store(series={nowmod.GAME_KEY: [(t, 1) for t in times]})
    a = Anticipator(store, [broken, lambda: ran.append(1)])
    assert a.check(ts(9, 21) - nowmod.ANTICIPATE_BEFORE / 2) is True
    assert ran == [1] and store.added


def test_snapshot_reads_core_state(monkeypatch):
    monkeypatch.setattr("alice.core.service.read_state", lambda: {"mode": "x-mode"})
    s = snapshot(Store(last={"pc.foreground": (ts(1, 10), 0, "Code.exe")}), ts(1, 10, 1), flights=[])
    assert s.mode == "x-mode" and s.app and line(s).startswith("mode x-mode, in front: ")


def test_refresh_with_store(monkeypatch):
    class Ok:
        def __enter__(self):
            return Store()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("alice.core.store.Store", Ok)
    monkeypatch.setattr(nowmod, "snapshot", lambda st: Snapshot(at=0, mode="sessiz"))
    monkeypatch.setattr("alice.anticipate.ready_line", lambda: "")
    nowmod._refresh(3.0)
    assert nowmod._cache["line"] == "mode sessiz"


def test_voice_line_refreshes_in_background(monkeypatch):
    started = []

    class T:
        def __init__(self, target, args, daemon, name):
            started.append(name)

        def start(self):
            pass

    import threading

    monkeypatch.setattr(threading, "Thread", T)
    monkeypatch.setitem(nowmod._cache, "at", -1e9)
    monkeypatch.setitem(nowmod._cache, "busy", False)
    nowmod.voice_line(now=100.0)
    assert started == ["alice-now"]
