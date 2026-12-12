"""Presence paths test_presence.py doesn't reach: measuring idle time on each OS, the calendar, mail and morning
extras, the fallback greeting and the greeter's edge cases. Runs on fakes only."""

from __future__ import annotations

import ctypes
import json
import subprocess
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice import presence
from alice.memory import LongMemory
from alice.presence import Greeter


def cfg(**greeting):
    return SimpleNamespace(data={"greeting": {"quiet_hours": "", **greeting}})


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


# --------------------------------------------------------------------------------- idle time
def run_result(stdout="", returncode=0):
    return lambda *a, **k: SimpleNamespace(stdout=stdout, returncode=returncode)


def test_idle_on_linux_uses_xprintidle(monkeypatch):
    monkeypatch.setattr(presence.sys, "platform", "linux")
    monkeypatch.setattr(presence.subprocess, "run", run_result("2500\n"))
    assert presence.idle_seconds() == 2.5
    monkeypatch.setattr(presence.subprocess, "run", run_result("", 1))
    assert presence.idle_seconds() is None
    monkeypatch.setattr(presence.subprocess, "run", run_result("not a number"))
    assert presence.idle_seconds() is None
    monkeypatch.setattr(presence.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
    assert presence.idle_seconds() is None
    monkeypatch.setattr(
        presence.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("xprintidle", 5))
    )
    assert presence.idle_seconds() is None


def test_idle_on_macos_reads_hid_idle_time(monkeypatch):
    monkeypatch.setattr(presence.sys, "platform", "darwin")
    out = '  | |   "Other" = 5\n  | |   "HIDIdleTime" = 3000000000\n'
    monkeypatch.setattr(presence.subprocess, "run", run_result(out))
    assert presence.idle_seconds() == 3.0
    monkeypatch.setattr(presence.subprocess, "run", run_result('  "Other" = 5\n'))
    assert presence.idle_seconds() is None


class User32:
    def __init__(self, ok=True, last=1000):
        self.ok, self.last = ok, last

    def GetLastInputInfo(self, ref):  # noqa: N802 - Win32 name
        ref._obj.dwTime = self.last
        return self.ok


def windows(monkeypatch, user32, tick):
    monkeypatch.setattr(presence.sys, "platform", "win32")
    windll = SimpleNamespace(user32=user32, kernel32=SimpleNamespace(GetTickCount=lambda: tick))
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)


def test_idle_on_windows_from_last_input(monkeypatch):
    windows(monkeypatch, User32(last=1000), 6000)
    assert presence.idle_seconds() == 5.0


def test_idle_on_windows_survives_tick_count_wrap(monkeypatch):
    windows(monkeypatch, User32(last=0xFFFFFF00), 0x100)  # GetTickCount wrapped after ~49 days
    assert presence.idle_seconds() == pytest.approx(0x200 / 1000.0)


def test_idle_on_windows_when_call_fails(monkeypatch):
    windows(monkeypatch, User32(ok=False), 6000)
    assert presence.idle_seconds() is None


def test_away_text():
    assert presence._away_text(25 * 3600) == "since yesterday"
    assert presence._away_text(3 * 3600) == "about 3 hours"
    assert presence._away_text(80 * 60) == "80 minutes"


# --------------------------------------------------------------------------------- calendar and mail
@pytest.fixture
def calendar(monkeypatch):
    import alice.connect.manifest as manifest
    import alice.connect.runner as runner

    state = {"manifests": {}, "ready": True, "data": {}, "calls": []}
    monkeypatch.setattr(manifest, "discover", lambda c: (state["manifests"], []))
    monkeypatch.setattr(runner, "ready", lambda m: (state["ready"], ""))

    def call(m, act, args, client=None, cache=True):
        state["calls"].append((act, args, cache))
        if isinstance(state["data"], Exception):
            raise state["data"]
        return state["data"]

    monkeypatch.setattr(runner, "call", call)
    return state


def test_today_events_without_calendar(calendar):
    now = datetime(2026, 10, 22, 9).astimezone()
    assert presence.today_events(None, now) == []
    calendar["manifests"] = {"google_calendar": SimpleNamespace(actions={"upcoming": "up"})}
    calendar["ready"] = False
    assert presence.today_events(None, now) == []
    assert calendar["calls"] == []


def test_today_events_lists_rest_of_day(calendar):
    calendar["manifests"] = {"google_calendar": SimpleNamespace(actions={"upcoming": "up"})}
    calendar["data"] = {
        "items": [
            {"summary": "Dişçi", "start": {"dateTime": "2026-10-22T15:00:00+03:00"}},
            {"summary": "Doğum günü", "start": {"date": "2026-10-22"}},
            {"start": {"dateTime": "2026-10-22T16:00:00+03:00"}},  # no title: skipped
        ]
    }
    now = datetime(2026, 10, 22, 9, 30).astimezone()
    assert presence.today_events(None, now) == ["15:00 Dişçi", "all day Doğum günü"]
    act, args, cache = calendar["calls"][0]
    assert act == "up" and cache is False and args["maxResults"] == 8
    assert args["timeMin"].startswith("2026-10-22T09:30") and args["timeMax"].startswith("2026-10-22T23:59")


def test_today_events_unreachable_calendar(calendar):
    calendar["manifests"] = {"google_calendar": SimpleNamespace(actions={"upcoming": "up"})}
    calendar["data"] = RuntimeError("ağ yok")
    assert presence.today_events(None, datetime(2026, 10, 22, 9).astimezone()) == []
    calendar["data"] = None
    assert presence.today_events(None, datetime(2026, 10, 22, 9).astimezone()) == []


def test_unread_mail(monkeypatch):
    import alice.tools.gmail as gmail

    monkeypatch.setattr(gmail, "important_unread", lambda c, limit=5: [f"okul: {limit}"])
    assert presence.unread_mail(None) == ["okul: 5"]
    monkeypatch.setattr(gmail, "important_unread", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("yok")))
    assert presence.unread_mail(None) == []


# --------------------------------------------------------------------------------- morning extras
@pytest.fixture
def morning_sources(monkeypatch, tmp_path):
    import alice.extras.brief as brief
    import alice.health_report as health_report

    state = {
        "weather": "Ankara: 5°C, karlı",
        "gather": {"today": "Fizik, Kimya", "left_from_yesterday": ["fatura"]},
        "seen": [],
    }

    def weather(city, auto=False):
        state["seen"].append(("weather", city, auto))
        if isinstance(state["weather"], Exception):
            raise state["weather"]
        return state["weather"]

    def gather(b, now=None, weather_fn=None):
        state["seen"].append(("gather", weather_fn("x")))
        if isinstance(state["gather"], Exception):
            raise state["gather"]
        return state["gather"]

    path = tmp_path / "health.json"
    monkeypatch.setattr(brief, "weather", weather)
    monkeypatch.setattr(brief, "gather", gather)
    monkeypatch.setattr(health_report, "state_path", lambda: path)
    state["health_path"] = path
    return state


def test_morning_info_collects_everything(morning_sources):
    morning_sources["health_path"].write_text(json.dumps({"pending": {"body": "disk dolmak üzere"}}), encoding="utf-8")
    c = SimpleNamespace(data={"brief": {"city": "Ankara", "days": {"mon": "Fizik"}}})
    out = presence.morning_info(c, datetime(2026, 10, 22, 8))
    assert out == {
        "weather": "Ankara: 5°C, karlı",
        "program": "Fizik, Kimya",
        "notes": ["fatura"],
        "health": "disk dolmak üzere",
    }
    assert ("weather", "Ankara", True) in morning_sources["seen"]
    assert ("gather", "") in morning_sources["seen"]  # weather is not fetched twice


def test_morning_info_without_schedule_or_sources(morning_sources):
    morning_sources["weather"] = RuntimeError("ağ yok")
    morning_sources["gather"] = RuntimeError("bozuk")
    assert presence.morning_info(SimpleNamespace(data={}), datetime(2026, 10, 22, 8)) == {}
    morning_sources["gather"] = {"today": "Fizik"}
    out = presence.morning_info(None, datetime(2026, 10, 22, 8))
    assert out == {"notes": []}  # no [brief] days: no schedule line


def test_morning_info_ignores_bad_health_file(morning_sources):
    morning_sources["health_path"].write_text("{bozuk", encoding="utf-8")
    assert "health" not in presence.morning_info(None, datetime(2026, 10, 22, 8))
    morning_sources["health_path"].write_text(json.dumps({"pending": {}}), encoding="utf-8")
    assert "health" not in presence.morning_info(None, datetime(2026, 10, 22, 8))


# --------------------------------------------------------------------------------- briefing and compose
def test_briefing_without_memory(monkeypatch):
    monkeypatch.setattr(presence, "today_events", lambda c, n: [])
    monkeypatch.setattr(presence, "unread_mail", lambda c: ["okul: proje"])
    b = presence.briefing(None, None, 7200, datetime(2026, 10, 22, 20))
    assert b["followups"] == [] and b["greeting"] == "Good evening" and b["away"] == "about 2 hours"
    assert presence.has_news(b)


def base(**kw):
    return {"greeting": "Good morning", "away": "about 8 hours", "followups": [], "events": [], "mail": [], **kw}


class Router:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def chat(self, role, msgs, **kw):
        self.calls.append((msgs[0]["content"], kw))
        if self.error:
            raise self.error
        return SimpleNamespace(message={"content": self.reply})


def test_compose_morning_prompt_gets_more_room():
    r = Router("Günaydın, bugün kar var.")
    morning = {"weather": "karlı", "program": "", "notes": ["fatura", "kargo"], "health": ""}
    assert presence.compose(base(morning=morning), None, r) == "Günaydın, bugün kar var."
    prompt, kw = r.calls[0]
    assert kw["max_tokens"] == 380 and "fatura; kargo" in prompt and "Today's schedule: (none)" in prompt
    r2 = Router("Merhaba")
    presence.compose(base(), None, r2)
    assert r2.calls[0][1]["max_tokens"] == 220 and "first welcome of the day" not in r2.calls[0][0]


@pytest.mark.parametrize("router", [Router("   "), Router(error=RuntimeError("model yok"))])
def test_compose_falls_back_without_model_answer(router):
    text = presence.compose(base(mail=["a", "b"], morning={"weather": "Ankara: karlı"}), None, router)
    assert text.startswith("Good morning") and "Ankara: karlı." in text and "2" in text


# --------------------------------------------------------------------------------- greeter
def test_greeter_ignores_damaged_state_file(tmp_path):
    st = tmp_path / "g.json"
    for body in ("{bozuk", "[1, 2]"):
        st.write_text(body, encoding="utf-8")
        assert Greeter(cfg(), lambda n: True, state_path=st).last_day == ""


def test_greeter_default_state_file_lives_in_alice_home():
    from alice.config import alice_home

    assert Greeter(cfg(), lambda n: True).state_path == alice_home() / "greeting-state.json"


def test_tick_off_or_unmeasurable():
    assert not Greeter(cfg(enabled=False), lambda n: pytest.fail("kapalı"), idle=lambda: 0.0).tick()
    assert not Greeter(cfg(), lambda n: pytest.fail("ölçülemiyor"), idle=lambda: None).tick()


def test_tick_waits_until_user_is_really_back():
    idle = iter([9000.0, 120.0])
    g = Greeter(
        cfg(), lambda n: pytest.fail("henüz dönmedi"), idle=lambda: next(idle), clock=lambda: datetime(2026, 10, 22, 15)
    )
    assert not g.tick() and g.away_since is not None
    assert not g.tick()  # input 2 minutes ago: not back yet
    assert g.away_since is not None


def test_tick_morning_start_skipped_in_quiet_hours(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(presence.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: started.append(kw)))
    g = Greeter(
        cfg(quiet_hours="06:00-09:00"),
        lambda n: True,
        idle=lambda: 5.0,
        clock=lambda: datetime(2026, 10, 22, 7),
        state_path=tmp_path / "g.json",
    )
    assert not g.tick() and started == []


def test_greet_skips_while_another_greeting_runs():
    g = Greeter(cfg(), lambda n: pytest.fail("ikinci karşılama"), idle=lambda: 0.0)
    g._busy.acquire()
    try:
        assert g.greet(7200) == ""
    finally:
        g._busy.release()


def test_greet_without_morning_extras_when_they_fail(tmp_path):
    sent = []
    g = Greeter(
        cfg(),
        lambda n: sent.append(n) or True,
        idle=lambda: 0.0,
        clock=lambda: datetime(2026, 10, 22, 8),
        morning=lambda c, n: (_ for _ in ()).throw(RuntimeError("hava durumu yok")),
        state_path=tmp_path / "g.json",
    )
    assert g.greet(7200).startswith("Good morning")
    assert sent and json.loads((tmp_path / "g.json").read_text(encoding="utf-8")) == {"last_day": "2026-10-22"}


def test_greet_counts_even_if_state_file_cannot_be_written(tmp_path):
    g = Greeter(
        cfg(),
        lambda n: True,
        idle=lambda: 0.0,
        clock=lambda: datetime(2026, 10, 22, 15),
        state_path=tmp_path / "yok" / "g.json",
    )
    assert g.greet(7200)
    assert g.last_day == "2026-10-22" and g.last_greet > 0


def test_after_marks_asked_followups_but_keeps_unfinished_work():
    mem = LongMemory(":memory:", {})
    now = datetime(2026, 10, 22, 15)
    ask = mem.add_followup("Sınavı sor.", now.timestamp() - 60, "ask")
    work = mem.add_followup("Raporu bitir.", now.timestamp() - 60, "open")
    g = Greeter(cfg(), lambda n: True, memory=lambda: mem, idle=lambda: 0.0, clock=lambda: now)
    assert g.greet(7200)
    left = {f.id for f in mem.followups()}
    assert ask not in left and work in left


def test_after_swallows_memory_and_voice_errors():
    class Mem:
        def record(self, *a):
            raise RuntimeError("hafıza kapalı")

    voice = SimpleNamespace(
        speaker=SimpleNamespace(wait=lambda t: (_ for _ in ()).throw(RuntimeError("ses yok"))), follow_up=5.0
    )
    g = Greeter(cfg(), lambda n: True)
    g.voice = voice
    g._after(Mem(), base(), "Merhaba")  # nothing escapes


def test_after_without_memory_or_voice():
    Greeter(cfg(), lambda n: True)._after(None, base(), "Merhaba")
