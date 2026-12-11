"""Covers the paths of alice/health_report.py that test_health_report.py leaves out."""

from __future__ import annotations

import json
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

from alice import health_report as hr
from alice.core.store import Store
from alice.doctor import Check


def _now(hour=10, day=20):
    return datetime(2026, 10, day, hour).timestamp()


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(hr, "alice_home", lambda: tmp_path)
    return tmp_path


def _collect(store=None, checks=(), usage=None, now=None):
    return hr.collect(None, store, now=_now() if now is None else now, doctor_checks=lambda: list(checks),
                      usage={} if usage is None else usage)


# state file


def test_state_path_is_in_alice_home(home):
    assert hr.state_path() == home / "health-report.json"


def test_load_handles_missing_and_broken_files(tmp_path):
    assert hr._load(tmp_path / "none.json") == {}
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert hr._load(tmp_path / "bad.json") == {}


def test_save_round_trips_and_keeps_unicode(tmp_path):
    path = tmp_path / "sub" / "st.json"
    hr._save(path, {"said": {"error:hafıza işi": 1.0}})
    assert "hafıza işi" in path.read_text(encoding="utf-8")
    assert hr._load(path) == {"said": {"error:hafıza işi": 1.0}}


def test_save_ignores_an_unwritable_path(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    hr._save(blocker / "st.json", {"a": 1})  # parent is a file: OSError is swallowed
    assert blocker.read_text(encoding="utf-8") == "x"


# collect: doctor checks


def test_collect_runs_the_real_doctor_when_no_checks_are_given(monkeypatch):
    seen = {}

    def run_all(cfg, network=True):
        seen["args"] = (cfg, network)
        return [Check("Takvim", "fail", "404")]

    monkeypatch.setitem(sys.modules, "alice.doctor", types.SimpleNamespace(run_all=run_all))
    import alice

    monkeypatch.setattr(alice, "doctor", sys.modules["alice.doctor"], raising=False)
    found = hr.collect("cfg", None, now=_now(), network=False, usage={})
    assert seen["args"] == ("cfg", False) and found == {"doctor:Takvim": "Takvim: 404"}


def test_collect_reports_when_the_checks_crash():
    def boom():
        raise RuntimeError("x" * 300)

    found = hr.collect(None, None, now=_now(), doctor_checks=boom, usage={})
    assert list(found) == ["doctor"] and found["doctor"].startswith("the checks did not run: ")
    assert found["doctor"].endswith("x" * 120) and "x" * 121 not in found["doctor"]


def test_collect_skips_warnings_whose_fallback_works():
    checks = [Check("OCR", "warn", "yavaş", "not a problem, the fallback works"),
              Check("Ses", "warn", "mikrofon yok", "plug one in"),
              Check("Sürüm", "ok", "güncel"), Check("Blender", "off", "kurulu değil")]
    found = _collect(checks=checks)
    assert found == {"doctor:Ses": "Ses: mikrofon yok (fix: plug one in)"}


def test_collect_fail_without_fix_has_no_fix_suffix():
    assert _collect(checks=[Check("Gmail", "fail", "token yok")]) == {"doctor:Gmail": "Gmail: token yok"}


# collect: store


def test_collect_counts_only_repeated_errors_and_shows_the_newest():
    store = Store(":memory:")
    now = _now()
    store.add_event("error", "takvim", "eski", ts=now - 300)
    store.add_event("error", "takvim", "orta", ts=now - 200)
    store.add_event("error", "takvim", "yeni " + "y" * 200, ts=now - 100)
    store.add_event("error", "tek sefer", "bir kez", ts=now - 100)
    store.add_event("error", "takvim", "dün", ts=now - 90000)  # older than 24 hours
    store.add_event("info", "bilgi", "x", ts=now - 10)
    store.add_event("info", "bilgi", "x", ts=now - 20)
    store.add_event("info", "bilgi", "x", ts=now - 30)
    found = _collect(store)
    assert list(found) == ["error:takvim"]
    assert found["error:takvim"] == "takvim (3 kez, son: " + ("yeni " + "y" * 200)[:100] + ")"


def test_collect_disk_needs_a_recent_reading_of_at_least_90():
    store = Store(":memory:")
    now = _now()
    store.add("pc.disk.c.percent", 90.0, ts=now - 60)
    store.add("pc.disk.d.percent", 89.9, ts=now - 60)
    store.add("pc.disk.e.percent", 99.0, ts=now - 7200)  # not read in the last hour
    store.add("pc.disk.f.percent", None, ts=now - 60, text="n/a")
    assert _collect(store) == {"disk:C": "C: diski %90 dolu"}


def test_collect_flags_a_database_over_500_mb(monkeypatch, tmp_path):
    db = tmp_path / "core.db"
    db.write_bytes(b"")
    store = types.SimpleNamespace(path=str(db), events=lambda **k: [], keys=lambda *a, **k: [], last=lambda k: None)
    real_stat = Path.stat

    def stat(self, *a, **k):
        st = real_stat(self, *a, **k)
        if self == db:
            return types.SimpleNamespace(st_size=600 * 2**20)
        return st

    monkeypatch.setattr(Path, "stat", stat)
    assert _collect(store) == {"db": "core.db 600 MB oldu"}


def test_collect_ignores_a_small_or_missing_database(tmp_path):
    small = tmp_path / "core.db"
    small.write_bytes(b"x" * 10)
    base = dict(events=lambda **k: [], keys=lambda *a, **k: [], last=lambda k: None)
    assert _collect(types.SimpleNamespace(path=str(small), **base)) == {}
    assert _collect(types.SimpleNamespace(path=str(tmp_path / "none.db"), **base)) == {}
    assert _collect(types.SimpleNamespace(path=None, **base)) == {}  # in-memory store: TypeError swallowed


# collect: usage


def test_collect_reads_usage_json_from_alice_home(home):
    (home / "usage.json").write_text(json.dumps({"2026-10-19": {"m:x": {"requests": 0, "errors": 3}},
                                                 "2026-10-20": {"m:x": {"requests": 1, "errors": 3}}}),
                                     encoding="utf-8")
    found = hr.collect(None, None, now=_now(), doctor_checks=lambda: [])
    assert list(found) == ["model:m:x"] and "6 of 7" in found["model:m:x"]


@pytest.mark.parametrize("text", [None, "{broken"])
def test_collect_without_readable_usage_json(home, text):
    if text is not None:
        (home / "usage.json").write_text(text, encoding="utf-8")
    assert hr.collect(None, None, now=_now(), doctor_checks=lambda: []) == {}


def test_collect_model_thresholds():
    usage = {"2026-10-20": {"few": {"requests": 0, "errors": 4},          # under MODEL_MIN_ERRORS
                            "even": {"requests": 5, "errors": 5},         # not more errors than successes
                            "bad": {"requests": 2, "errors": 5},
                            "nulls": {"requests": None, "errors": None}},
             "2026-10-10": {"old": {"requests": 0, "errors": 50}}}        # outside the two days
    assert list(_collect(usage=usage)) == ["model:bad"]


# report


def test_report_on_force_runs_before_morning_and_inside_the_interval(tmp_path):
    path = tmp_path / "st.json"
    kw = dict(doctor_checks=lambda: [Check("Takvim", "fail", "404")], usage={}, path=path)
    sent = []
    send = lambda t, b: sent.append(t) or True  # noqa: E731
    assert hr.report(None, None, send, now=_now(hour=7), force=True, **kw) == "• Takvim: 404"
    assert hr.report(None, None, send, now=_now(hour=7) + 60, force=True, **kw) is None  # said already
    assert sent == ["ALICE health report: 1 problems"]
    assert hr._load(path)["last_run"] == _now(hour=7) + 60


def test_report_force_ignores_a_pending_report(tmp_path):
    path = tmp_path / "st.json"
    hr._save(path, {"pending": {"title": "old", "body": "old body"}})
    kw = dict(doctor_checks=lambda: [], usage={}, path=path)
    assert hr.report(None, None, lambda t, b: True, now=_now(), force=True, **kw) is None


def test_report_keeps_pending_when_the_retry_is_muted_too(tmp_path):
    path = tmp_path / "st.json"
    hr._save(path, {"pending": {"title": "t", "body": "b"}})
    assert hr.report(None, None, lambda t, b: False, now=_now(), path=path) == "b"
    assert hr._load(path)["pending"] == {"title": "t", "body": "b"}


def test_report_reminds_an_ongoing_problem_after_three_days(tmp_path):
    path = tmp_path / "st.json"
    kw = dict(doctor_checks=lambda: [Check("Gmail", "fail", "token")], usage={}, path=path)
    sent = []
    send = lambda t, b: sent.append(b) or True  # noqa: E731
    now = _now()
    hr.report(None, None, send, now=now, **kw)
    assert hr.report(None, None, send, now=now + 2 * 86400, **kw) is None
    assert hr.report(None, None, send, now=now + 3 * 86400, **kw) == "• Gmail: token"
    assert len(sent) == 2


def test_report_new_and_fixed_in_one_message(tmp_path):
    path = tmp_path / "st.json"
    checks = [Check("Gmail", "fail", "token")]
    kw = dict(doctor_checks=lambda: list(checks), usage={}, path=path)
    sent = []
    send = lambda t, b: sent.append((t, b)) or True  # noqa: E731
    now = _now()
    hr.report(None, None, send, now=now, **kw)
    checks[:] = [Check("Takvim", "fail", "404")]
    body = hr.report(None, None, send, now=now + 86400, **kw)
    assert body == "• Takvim: 404\nFixed: Gmail"
    assert sent[-1][0] == "ALICE health report: 1 problems"
    assert set(hr._load(path)["said"]) == {"doctor:Takvim"}


def test_report_uses_the_default_state_path(home):
    body = hr.report(None, None, lambda t, b: True, now=_now(), doctor_checks=lambda: [Check("X", "fail", "y")],
                     usage={})
    assert body == "• X: y" and (home / "health-report.json").exists()


# summary_now


def test_summary_now_lists_every_problem():
    text = hr.summary_now(None, None, doctor_checks=lambda: [Check("A", "fail", "a"), Check("B", "fail", "b")],
                          usage={})
    assert text == "2 problems:\n• A: a\n• B: b"
