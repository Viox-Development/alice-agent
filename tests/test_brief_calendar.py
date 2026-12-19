"""#1261: the morning brief has today's Google Calendar when it is connected (Settings promises the calendar)."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from alice.extras import brief

NOW = datetime(2026, 12, 21, 8, 0)


@pytest.fixture
def cal(monkeypatch):
    """A fake google_calendar manifest: `state` sets whether it is connected and what the API answers."""
    from alice.connect import manifest, runner

    state: dict[str, Any] = {"ready": True, "items": [], "error": None, "calls": []}
    m = SimpleNamespace(name="google_calendar", actions={"upcoming": "upcoming-action"})
    monkeypatch.setattr(manifest, "discover", lambda cfg=None, emit=None: ({"google_calendar": m}, []))
    monkeypatch.setattr(runner, "ready", lambda mm: (state["ready"], ""))

    def call(mm, act, args, client=None, cache=True):
        state["calls"].append((act, args, cache))
        if state["error"]:
            raise state["error"]
        return {"items": state["items"]}

    monkeypatch.setattr(runner, "call", call)
    return state


def test_connected_calendar_lists_todays_events(cal):
    cal["items"] = [{"summary": "Dentist", "start": {"dateTime": "2026-12-21T15:00:00+03:00"}},
                    {"summary": "Holiday", "start": {"date": "2026-12-21"}},
                    {"start": {"dateTime": "2026-12-21T16:00:00+03:00"}}]  # no title: left out
    assert brief.calendar_today(object(), NOW) == ["15:00 Dentist", "all day Holiday"]
    ((act, args, cache),) = cal["calls"]
    assert act == "upcoming-action" and cache is False and args["maxResults"] == 10
    assert args["timeMin"].startswith("2026-12-21T08:00") and args["timeMax"].startswith("2026-12-21T23:59:59")


def test_not_connected_calendar_is_left_out(cal):
    cal["ready"] = False
    assert brief.calendar_today(object(), NOW) is None
    assert cal["calls"] == []


def test_no_calendar_manifest_is_left_out(monkeypatch):
    from alice.connect import manifest

    monkeypatch.setattr(manifest, "discover", lambda cfg=None, emit=None: ({}, []))
    assert brief.calendar_today(object(), NOW) is None


def test_calendar_that_cannot_be_read_says_so(cal):
    cal["error"] = OSError("offline")
    assert brief.calendar_today(object(), NOW) == "could not read the calendar (OSError)"


def test_gather_and_render_put_the_calendar_in_the_brief(monkeypatch):
    from alice.extras import notes

    monkeypatch.setattr(notes, "search", lambda *a, **k: [])
    seen: list[Any] = []
    cfg = object()
    data = brief.gather({}, now=NOW, weather_fn=lambda c: "sunny", config=cfg,
                        calendar_fn=lambda c, now: seen.append((c, now)) or ["15:00 Dentist"])
    assert data["calendar"] == ["15:00 Dentist"] and seen == [(cfg, NOW)]
    assert "calendar: 15:00 Dentist" in brief.render(data)
    # Connected but empty: the brief says so; not connected: no calendar line at all.
    assert "calendar: none" in brief.render(brief.gather({}, now=NOW, weather_fn=lambda c: "", config=cfg,
                                                         calendar_fn=lambda c, now: []))
    assert "calendar" not in brief.gather({}, now=NOW, weather_fn=lambda c: "", config=cfg,
                                          calendar_fn=lambda c, now: None)
    # Without the whole config (presence, anticipation use only the schedule) the calendar isn't asked for.
    assert "calendar" not in brief.gather({}, now=NOW, weather_fn=lambda c: "",
                                          calendar_fn=lambda c, now: pytest.fail("asked"))

