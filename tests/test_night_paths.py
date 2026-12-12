"""alice/night.py: state writes, broken chat and flight files, insight branches, the morning flow and the CLI."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice import night


def ev(ts, kind="flight", title="Uçuş", body=""):
    return SimpleNamespace(ts=ts, kind=kind, title=title, body=body, severity="info", topic="")


class Store:
    def __init__(self, events=()):
        self._events = list(events)

    def events(self, since=None, kind=None, limit=50):
        return [e for e in self._events if e.ts >= (since or 0)]

    def add_event(self, *a, **k):
        pass


def ts(day: int, hour: int, minute: int = 0, month: int = 10) -> float:
    return datetime(2026, month, day, hour, minute).timestamp()


# ----------------------------------------------------------------------- state
def test_save_state_retries_then_gives_up(monkeypatch):
    calls = []

    def locked(src, dst):
        calls.append(src)
        raise PermissionError("in use")

    monkeypatch.setattr(night.os, "replace", locked)
    monkeypatch.setattr(night.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        night._save_state(ran="2026-10-01")
    assert len(calls) == 10
    assert not list(night.state_path().parent.glob("*.tmp"))


def test_save_state_retry_succeeds(monkeypatch):
    real = night.os.replace
    tries = []

    def flaky(src, dst):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(night.os, "replace", flaky)
    monkeypatch.setattr(night.time, "sleep", lambda s: None)
    night._save_state(told="2026-10-02")
    assert night._state()["told"] == "2026-10-02"


# -------------------------------------------------------------------- findings
def test_repeated_errors_stop_below_threshold():
    evs = [ev(i, kind="error", title="takvim hata") for i in range(3)] + [ev(9, kind="error", title="tek seferlik")]
    assert [f.count for f in night.repeated_errors(evs)] == [3]


def write_session(d, name, msgs):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(msgs), encoding="utf-8")


@pytest.mark.parametrize("msgs", [
    [{"role": "assistant", "tool_calls": ["x"]}],
    [{"role": "assistant", "tool_calls": [{"function": "s"}]}],
    [{"role": "assistant", "tool_calls": 5}],
    [{"role": "user", "content": 5}],
    [{"role": "user", "content": [{"text": 5}, "metin", {"text": "selam"}]}],
    ["mesaj", None],
])
def test_struggles_skip_broken_messages(tmp_path, msgs):
    write_session(tmp_path / "s", "a.json", msgs)
    assert night.struggles(tmp_path / "s", 0) == []


def test_struggles_unreadable_folder(tmp_path, monkeypatch):
    def boom(self, pattern):
        raise OSError("gone")

    monkeypatch.setattr(night.Path, "glob", boom)
    assert night.struggles(tmp_path, 0) == []


def test_struggles_merge_same_finding(tmp_path):
    call = {"function": {"name": "screen", "arguments": "{}"}}
    msgs = [{"role": "user", "content": "notu kaydet"},
            {"role": "assistant", "tool_calls": [call, call, call]}]
    write_session(tmp_path / "s", "a.json", msgs)
    write_session(tmp_path / "s", "b.json", msgs)
    found = night.struggles(tmp_path / "s", 0)
    assert len(found) == 1 and found[0].count == 2 * night.STUCK_REPEAT


# -------------------------------------------------------------------- insights
def test_insights_longer_after_late_nights_and_by_hour():
    flights = []
    for day in range(1, 21):
        if day % 2 == 0:
            flights.append({"start_wall": ts(day + 1 if day < 20 else day, 2), "duration_s": 300})
        prev_late = (day - 1) % 2 == 0 and day > 1
        for k in range(3):
            flights.append({"start_wall": ts(day, 19, k * 10), "duration_s": 900 if prev_late else 200})
    out = night.insights(flights)
    assert any(o.startswith("Interesting: after nights you played late") for o in out)
    assert any("minutes on average in the" in o for o in out)


@pytest.mark.parametrize("bad", [
    {"start_wall": "dün", "duration_s": 300},
    {"start_wall": 1e30, "duration_s": 300},
    {"start_wall": True, "duration_s": 300},
    {"start_wall": 1_790_000_000, "duration_s": "uzun"},
    {"start_wall": 1_790_000_000, "duration_s": float("nan")},
    {"start_wall": 1_790_000_000, "duration_s": [1]},
    ["liste"],
])
def test_insights_skip_broken_flights(bad):
    good = [{"start_wall": ts(1 + i % 20, 19), "duration_s": "300"} for i in range(25)]
    assert night.insights(good + [bad] * 30) == night.insights(good)


# ------------------------------------------------------------------- tomorrow
def test_tomorrow_memory_error():
    class Mem:
        def due_followups(self, *a, **k):
            raise RuntimeError("db locked")

    assert night.tomorrow(Mem(), 0.0) == []


# ------------------------------------------------------------------ analyze/run
def test_analyze_finds_false_wakes(tmp_path):
    now = ts(2, 9, month=11)
    log = tmp_path / "voice.log"
    log.write_text("\n".join(f"2026-11-02 03:0{i}:00 uyandı [base 0.5sn]: Eşek eşek {i}" for i in range(5)),
                   encoding="utf-8")
    found = night.analyze(Store(), now, voice_log=log, core_log=tmp_path / "yok.log", sessions=tmp_path / "s")
    assert any(f.kind == "wake" for f in found)


def test_run_loads_flight_history(tmp_path, monkeypatch):
    monkeypatch.setattr("alice.sims.flight.load_history", lambda limit: [{"start_wall": "x"}])
    r = night.run(Store(), None, ts(3, 4), voice_log=tmp_path / "y", core_log=tmp_path / "y", sessions=tmp_path / "s")
    assert r["insights"] == [] and r["path"].endswith(".md")


# -------------------------------------------------------------------- morning
def test_maybe_tell_without_report_or_text(tmp_path):
    day = datetime.fromtimestamp(ts(5, 9)).strftime("%Y-%m-%d")
    night._save_state(ran=day)
    assert night.maybe_tell(lambda t, b: True, ts(5, 9)) is False  # no report file
    night.reports_dir().mkdir(parents=True, exist_ok=True)
    (night.reports_dir() / f"{day}.json").write_text('{"findings": [], "insights": [], "tomorrow": []}',
                                                     encoding="utf-8")
    assert night.maybe_tell(lambda t, b: True, ts(5, 9)) is False  # nothing to say
    assert night._state()["told"] == day


def test_night_cmd_without_memory(monkeypatch, capsys):
    def broken(*a):
        raise RuntimeError("bozuk db")

    monkeypatch.setattr("alice.memory.shared_memory", broken)
    seen = []
    monkeypatch.setattr(night, "run", lambda st, mem: seen.append(mem) or {"date": "2026-10-01", "findings": [],
                                                                            "insights": [], "tomorrow": [], "path": "r"})
    assert night.night_cmd([]) == 0 and seen == [None]
    assert "(rapor: r)" in capsys.readouterr().out
