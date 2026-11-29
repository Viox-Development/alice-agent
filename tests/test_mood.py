from __future__ import annotations

from datetime import datetime
from pathlib import Path

from alice import mood


class FakeStore:
    """Minimal stand-in for the watch store: only `last("watch.hr")` is read."""

    def __init__(self, hr=None, age=0.0):
        self.hr = hr
        self.age = age
        self.keys = []

    def last(self, key):
        self.keys.append(key)
        if self.hr is None:
            return None
        return (NOW - self.age, str(self.hr))


NOW = 1764400000.0  # a real 2026 timestamp: Windows strptime().timestamp() cannot go near the epoch


def voice_log(path: Path, lines: list[str]) -> Path:
    stamp = datetime.fromtimestamp(NOW - 60).strftime("%Y-%m-%d %H:%M:%S")
    path.write_text(
        "".join(f"{stamp} heard: {line}\n" for line in lines), encoding="utf-8")
    return path


def quick_deaths(n: int) -> list[dict]:
    return [{"end_wall": NOW - 60 * i, "duration_s": 70.0, "touchdown_vv_ms": None}
            for i in range(n)]


def test_current_with_no_signals_is_calm(tmp_path):
    store = FakeStore()
    log = voice_log(tmp_path / "voice.log", [])
    m = mood.current(store, now=NOW, flights=[], voice_log=log)
    assert m.level == "sakin"
    assert (m.quick_deaths, m.swears, m.hr) == (0, 0, None)
    assert store.keys == ["watch.hr"]


def test_current_with_only_speech_is_tense(tmp_path):
    store = FakeStore()
    log = voice_log(tmp_path / "voice.log", ["amk bu ne", "amk", "siktir"])
    m = mood.current(store, now=NOW, flights=[], voice_log=log)
    assert m.swears >= 3
    assert m.level == "gergin"
    assert m.quick_deaths == 0


def test_current_with_only_high_heart_rate_stays_calm(tmp_path):
    store = FakeStore(hr=130, age=10)
    log = voice_log(tmp_path / "voice.log", [])
    m = mood.current(store, now=NOW, flights=[], voice_log=log)
    assert m.hr == 130.0
    assert m.level == "sakin"
    assert m.reasons and all("nab" in r for r in m.reasons)


def test_current_with_all_signals_is_tilt(tmp_path):
    store = FakeStore(hr=130, age=10)
    log = voice_log(tmp_path / "voice.log", ["amk bu ne", "amk", "siktir"])
    m = mood.current(store, now=NOW, flights=quick_deaths(3), voice_log=log)
    assert m.level == "tilt"
    assert m.quick_deaths == 3
    assert m.swears >= 3
    assert m.hr == 130.0
