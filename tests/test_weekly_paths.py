"""Paths of the weekly summary that test_weekly.py does not reach: memory, outages, modes, the model and the state file."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice.core import watchdogs
from alice.extras import weekly

SUNDAY_EVENING = datetime(2026, 11, 1, 20).timestamp()
WEEK_KEY = "2026-10-26"  # the Monday of that week


class FakeStore:
    def __init__(self, samples=(), spans=None, events=()):
        self.samples = list(samples)
        self.spans = spans or {}
        self.evs = list(events)
        self.asked: list = []

    def texts(self, key, since, until):
        self.asked.append((key, since, until))
        return list(self.samples)

    def mode_spans(self, mode, since, until):
        return list(self.spans.get(mode, []))

    def events(self, since, kind, limit):
        return list(self.evs)


def outage(minutes, title=watchdogs.OUTAGE):
    return SimpleNamespace(title=title, body=f"{minutes} min")


class FakeMem:
    def __init__(self, summaries=(), followups=(), broken=False):
        self._sums = list(summaries)
        self._fups = list(followups)
        self.broken = broken
        self.asked: list = []

    def summaries(self, n, within_days):
        self.asked.append((n, within_days))
        if self.broken:
            raise RuntimeError("db locked")
        return [SimpleNamespace(text=t) for t in self._sums]

    def followups(self, include_done):
        assert include_done is True
        return list(self._fups)


def fup(text, done=True, kind="remind", due=SUNDAY_EVENING - 3600):
    return SimpleNamespace(text=text, done=done, kind=kind, due=due)


class FakeRouter:
    def __init__(self, content="Güzel bir haftaydı.", error=None):
        self.content = content
        self.error = error
        self.calls: list = []

    def chat(self, model, messages, **kw):
        self.calls.append((model, messages, kw))
        if self.error:
            raise self.error
        return SimpleNamespace(message={"content": self.content})


def test_state_path_is_under_alice_home(tmp_path, monkeypatch):
    monkeypatch.setattr(weekly, "alice_home", lambda: tmp_path)
    assert weekly.state_path() == tmp_path / "weekly-state.json"


def test_app_minutes_counts_unknown_and_empty_names():
    samples = [(0, "Code.EXE"), (60, None), (120, "code.exe"), (240, "x")]
    assert weekly.app_minutes(samples) == {"code.exe": 3.0}  # None counts as "" and is ignored
    assert weekly.app_minutes([]) == {} and weekly.app_minutes([(0, "a.exe")]) == {}


def test_gather_loads_flights_from_history_when_none_are_given(monkeypatch):
    from alice.sims import flight

    asked = []
    monkeypatch.setattr(
        flight,
        "load_history",
        lambda limit: (
            asked.append(limit) or [{"aircraft": "F/A-18C", "start_wall": SUNDAY_EVENING - 60, "duration_s": 600}]
        ),
    )
    data = weekly.gather(None, now=SUNDAY_EVENING)
    assert asked == [200]
    assert data == {"flights": "1 flights, 10 min in total; F/A-18C 1"}


def test_gather_flights_orders_aircraft_and_keeps_four():
    week = SUNDAY_EVENING - 3600
    flights = (
        [{"aircraft": "A", "start_wall": week, "duration_s": 60}] * 3
        + [{"aircraft": "B", "start_wall": week, "duration_s": None}] * 2
        + [{"aircraft": c, "start_wall": week} for c in ("C", "D", "E")]
        + [
            {"start_wall": week, "touchdown_vv_ms": -2.24},
            {"start_wall": week, "touchdown_vv_ms": 3.0},
            {"start_wall": None, "aircraft": "old"},
        ]
    )
    data = weekly.gather(None, now=SUNDAY_EVENING, flights=flights)
    assert data["flights"] == "10 flights, 3 min in total; A 3, B 2, ? 2, C 1; softest landing 2.2 m/s"
    assert "old" not in data["flights"]


def test_gather_with_no_flights_this_week_adds_nothing():
    assert weekly.gather(None, now=SUNDAY_EVENING, flights=[{"start_wall": SUNDAY_EVENING - 8 * 86400}]) == {}


def test_gather_asks_the_store_for_the_last_seven_days():
    store = FakeStore()
    weekly.gather(store, now=SUNDAY_EVENING, flights=[])
    assert store.asked == [("pc.foreground", SUNDAY_EVENING - 7 * 86400, SUNDAY_EVENING)]


def test_gather_most_used_programs_names_and_hours():
    samples = [(i * 60.0, "dcs.exe") for i in range(91)] + [(91 * 60.0 + i * 60, "notepad.exe") for i in range(31)]
    data = weekly.gather(FakeStore(samples), now=SUNDAY_EVENING, flights=[])
    assert data["most used programs"] == "DCS 1.5 h, notepad 0.5 h"


def test_gather_outages_are_counted_with_both_titles():
    store = FakeStore(
        events=[
            outage(3),
            outage(4.5, watchdogs.OLD_OUTAGE),
            SimpleNamespace(title=watchdogs.OUTAGE, body="restored"),
            SimpleNamespace(title="Something else", body="9 min"),
        ]
    )
    data = weekly.gather(store, now=SUNDAY_EVENING, flights=[])
    assert data["internet outages"] == "3 times, 8 min in total"


def test_gather_modes_need_half_an_hour():
    store = FakeStore(spans={"flight": [(0, 1800), (5000, 5000 + 1800)], "dev": [(0, 29 * 60)]})
    data = weekly.gather(store, now=SUNDAY_EVENING, flights=[])
    assert data == {"game/flight mode": "1.0 h"}


def test_gather_memory_summaries_and_completed_reminders():
    long = "x" * 200
    mem = FakeMem(
        summaries=[long] + [f"s{i}" for i in range(13)],
        followups=[
            fup("su iç"),
            fup("açık", done=False),
            fup("not", kind="note"),
            fup("eski", due=SUNDAY_EVENING - 8 * 86400),
            fup("tarihsiz", due=None),
        ]
        + [fup(f"r{i}") for i in range(6)],
    )
    data = weekly.gather(None, mem, now=SUNDAY_EVENING, flights=[])
    assert mem.asked == [(30, 7)]
    convs = data["conversations"].split(" | ")
    assert len(convs) == 12 and convs[0] == "x" * 160 and convs[-1] == "s10"
    assert data["completed reminders"] == "su iç; r0; r1; r2; r3; r4"


def test_gather_without_memory_content_adds_nothing():
    assert weekly.gather(None, FakeMem(), now=SUNDAY_EVENING, flights=[]) == {}


def test_gather_survives_a_broken_memory():
    data = weekly.gather(
        None,
        FakeMem(broken=True),
        now=SUNDAY_EVENING,
        flights=[{"aircraft": "A", "start_wall": SUNDAY_EVENING, "duration_s": 60}],
    )
    assert list(data) == ["flights"]


def test_compose_uses_the_fast_model_with_persona_and_data(monkeypatch):
    import alice.config

    monkeypatch.setattr(alice.config, "personality_text", lambda: "P" * 2000)
    router = FakeRouter("  Harika bir hafta.  ")
    text = weekly.compose({"flights": "2 flights", "empty": ""}, router)
    assert text == "Harika bir hafta."
    ((model, messages, kw),) = router.calls
    assert model == "fast" and kw == {"temperature": 0.7, "max_tokens": 400}
    prompt = messages[0]["content"]
    assert "P" * 1500 + "\n" in prompt and "P" * 1501 not in prompt
    assert "- flights: 2 flights" in prompt and "empty" not in prompt


def test_compose_gives_a_default_persona_when_none_is_set(monkeypatch):
    import alice.config

    monkeypatch.setattr(alice.config, "personality_text", lambda: "")
    router = FakeRouter()
    weekly.compose({"a": "b"}, router)
    assert "(calm, brief, warm)" in router.calls[0][1][0]["content"]


@pytest.mark.parametrize(
    "router", [FakeRouter(content=""), FakeRouter(content=None), FakeRouter(error=RuntimeError("offline"))]
)
def test_compose_falls_back_to_the_template(router, monkeypatch):
    import alice.config

    monkeypatch.setattr(alice.config, "personality_text", lambda: "calm")
    text = weekly.compose({"flights": "2 flights", "conversations": "secret"}, router)
    assert text == weekly.compose({"flights": "2 flights", "conversations": "secret"})
    assert "2 flights" in text and "secret" not in text


def test_compose_template_capitalizes_labels_and_skips_empty_values():
    text = weekly.compose({"flights": "2 flights", "most used programs": "", "internet outages": "1 times"})
    label = weekly._("flights")
    assert text.startswith(weekly._("Your week in summary."))
    assert f"{label[0].upper()}{label[1:]}: 2 flights." in text
    assert weekly._("most used programs")[1:] not in text


@pytest.mark.parametrize("when", [datetime(2026, 11, 1, 18, 59), datetime(2026, 10, 31, 22), datetime(2026, 11, 2, 20)])
def test_maybe_send_waits_for_sunday_evening(when, tmp_path):
    sent = []
    result = weekly.maybe_send(
        None,
        None,
        None,
        lambda t, b: sent.append(b) or True,
        now=when.timestamp(),
        path=tmp_path / "w.json",
        flights=[],
    )
    assert result is None
    assert sent == [] and not (tmp_path / "w.json").exists()


def test_maybe_send_with_nothing_to_say_still_marks_the_week(tmp_path):
    path = tmp_path / "w.json"
    sent = []
    result = weekly.maybe_send(
        None, None, None, lambda t, b: sent.append(b) or True, now=SUNDAY_EVENING, path=path, flights=[]
    )
    assert result is None
    assert sent == [] and json.loads(path.read_text(encoding="utf-8")) == {"week": WEEK_KEY}


def test_maybe_send_retries_when_the_mode_mutes_it(tmp_path):
    path = tmp_path / "w.json"
    flights = [{"aircraft": "A", "start_wall": SUNDAY_EVENING, "duration_s": 60}]
    titles = []
    result = weekly.maybe_send(
        None, None, None, lambda t, b: titles.append(t) and False, now=SUNDAY_EVENING, path=path, flights=flights
    )
    assert result is None
    assert titles == [weekly._("Your week in summary")] and not path.exists()
    text = weekly.maybe_send(None, None, None, lambda t, b: True, now=SUNDAY_EVENING + 60, path=path, flights=flights)
    assert "1 flights" in text and json.loads(path.read_text(encoding="utf-8"))["week"] == WEEK_KEY


def test_maybe_send_keeps_other_state_and_reads_a_bad_file_as_empty(tmp_path):
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"week": "2026-10-19", "other": 1}), encoding="utf-8")
    flights = [{"aircraft": "A", "start_wall": SUNDAY_EVENING, "duration_s": 60}]
    result = weekly.maybe_send(None, None, None, lambda t, b: True, now=SUNDAY_EVENING, path=path, flights=flights)
    assert result
    assert json.loads(path.read_text(encoding="utf-8")) == {"week": WEEK_KEY, "other": 1}
    path.write_text("{not json", encoding="utf-8")
    result = weekly.maybe_send(None, None, None, lambda t, b: True, now=SUNDAY_EVENING, path=path, flights=flights)
    assert result


def test_maybe_send_creates_the_folder_and_survives_a_write_error(tmp_path, monkeypatch):
    path = tmp_path / "deep" / "w.json"
    flights = [{"aircraft": "A", "start_wall": SUNDAY_EVENING, "duration_s": 60}]
    result = weekly.maybe_send(None, None, None, lambda t, b: True, now=SUNDAY_EVENING, path=path, flights=flights)
    assert result
    assert path.is_file()

    def no_write(self, *a, **k):
        raise OSError("read-only")

    other = tmp_path / "ro" / "w.json"
    monkeypatch.setattr(type(other), "write_text", no_write)
    result = weekly.maybe_send(None, None, None, lambda t, b: True, now=SUNDAY_EVENING, path=other, flights=flights)
    assert result


def test_maybe_send_uses_the_default_state_path(tmp_path, monkeypatch):
    monkeypatch.setattr(weekly, "alice_home", lambda: tmp_path)
    result = weekly.maybe_send(None, None, None, lambda t, b: True, now=SUNDAY_EVENING, flights=[])
    assert result is None
    assert json.loads((tmp_path / "weekly-state.json").read_text(encoding="utf-8")) == {"week": WEEK_KEY}
