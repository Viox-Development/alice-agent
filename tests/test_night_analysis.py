"""Extra coverage for the session/log analysis helpers in alice/night.py (#484)."""

from __future__ import annotations

import json
import time
from datetime import datetime

import pytest

from alice import night


def test_pattern_normalises_numbers_and_units():
    assert night._pattern("Arkanda duman, saat 6, 1,2 km") == "arkanda duman, saat #, #"
    assert night._pattern("  Signed   in   42  times ") == "signed in # times"
    assert night._pattern("") == ""


def test_struggles_skips_malformed_and_old_sessions(tmp_path):
    good = tmp_path / "a.json"
    good.write_text(json.dumps({"messages": [
        {"role": "user", "content": "open the app"},
        {"role": "assistant", "tool_calls": [
            {"function": {"name": "click", "arguments": {"x": 1}}},
            {"function": {"name": "click", "arguments": {"x": 1}}},
            {"function": {"name": "click", "arguments": {"x": 1}}},
        ]},
    ]}), encoding="utf-8")
    (tmp_path / "broken.json").write_text("not json", encoding="utf-8")
    old = time.time() - 100
    assert any("Repeated the same step" in f.title for f in night.struggles(tmp_path, old))
    assert night.struggles(tmp_path, time.time() + 10) == []


def test_struggles_handles_missing_directory(tmp_path):
    assert night.struggles(tmp_path / "missing", 0) == []


def test_broken_tools_reports_disabled_but_not_removed(monkeypatch):
    from alice import selftools

    monkeypatch.setattr(selftools, "load_registry", lambda: {
        "bad": {"disabled": True, "errors": 3, "last_error": "boom"},
        "removed": {"disabled": True, "removed": True, "errors": 1},
        "fine": {"disabled": False, "errors": 0},
    })
    found = night.broken_tools()
    assert len(found) == 1 and "bad" in found[0].title and found[0].count == 3


def test_broken_tools_returns_empty_when_registry_unavailable(monkeypatch):
    from alice import selftools

    def boom():
        raise RuntimeError("no registry")

    monkeypatch.setattr(selftools, "load_registry", boom)
    assert night.broken_tools() == []


def test_day_of_moves_early_hours_to_previous_day():
    late = datetime(2026, 11, 28, 22, 0).timestamp()
    early = datetime(2026, 11, 29, 2, 0).timestamp()
    assert night._day_of(late) == "2026-11-28"
    assert night._day_of(early) == "2026-11-28"


def test_render_and_morning_text_summarise_the_report():
    report = {
        "date": "2026-11-28",
        "findings": [{"title": "Repeated crash", "count": 2, "detail": "d", "suggestion": "s"}],
        "insights": ["short flights"],
        "tomorrow": ["check the log"],
    }
    text = night.render(report)
    assert "Night report" in text and "Repeated crash" in text and "short flights" in text
    morning = night.morning_text(report)
    assert "I found 1 things overnight" in morning and "check the log" in morning
    assert night.morning_text({"date": "x", "findings": [], "insights": [], "tomorrow": []}) == ""


def test_maybe_tell_retries_when_notification_is_muted(tmp_path, monkeypatch):
    # A muted send must not mark the report as told, so the next call tries again.
    monkeypatch.setattr(night, "state_path", lambda: tmp_path / "state.json")
    monkeypatch.setattr(night, "reports_dir", lambda: tmp_path)
    now = datetime(2026, 11, 28, 9, 0).timestamp()
    day = "2026-11-28"
    (tmp_path / f"{day}.json").write_text(json.dumps({
        "date": day, "findings": [{"title": "x", "count": 1, "detail": "", "suggestion": ""}],
        "insights": [], "tomorrow": [],
    }), encoding="utf-8")
    night._save_state(ran=day)
    assert night.maybe_tell(lambda title, text: False, now) is False
    assert night._state().get("told") != day
    assert night.maybe_tell(lambda title, text: True, now) is True
    assert night._state().get("told") == day


def test_maybe_tell_ignores_report_from_another_day(tmp_path, monkeypatch):
    monkeypatch.setattr(night, "state_path", lambda: tmp_path / "state.json")
    now = datetime(2026, 11, 28, 9, 0).timestamp()
    night._save_state(ran="2026-11-27")
    assert night.maybe_tell(lambda title, text: True, now) is False
