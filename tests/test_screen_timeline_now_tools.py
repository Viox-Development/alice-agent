"""hud/screen.exclusive_fullscreen, the timeline tool and the now tool, driven without Windows or a real store."""

from __future__ import annotations

import ctypes
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest

from alice import now, timeline
from alice.hud import screen
from alice.tools import core as tools_core
from alice.tools import nowtool, timelinetool
from alice.tools.base import READ, ToolError
from alice.tools.nowtool import NowState
from alice.tools.timelinetool import TimelineSearch


# --------------------------------------------------------------------- screen
def notification_state(value: int, ret: int = 0):
    calls = []

    def query(ref):
        calls.append(ref)
        ref._obj.value = value
        return ret

    return SimpleNamespace(shell32=SimpleNamespace(SHQueryUserNotificationState=query)), calls


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def use(windll):
        monkeypatch.setattr(ctypes, "windll", windll, raising=False)

    return use


def test_screen_is_never_fullscreen_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(), raising=False)  # would raise if it were touched
    assert screen.exclusive_fullscreen() is False


@pytest.mark.parametrize(("value", "want"), [(screen.QUNS_RUNNING_D3D_FULL_SCREEN, True), (2, False), (1, False),
                                            (5, False)])
def test_screen_reads_the_notification_state(windows, value, want):
    windll, calls = notification_state(value)
    windows(windll)
    assert screen.exclusive_fullscreen() is want
    assert len(calls) == 1


def test_screen_failed_query_counts_as_not_fullscreen(windows):
    windll, _ = notification_state(screen.QUNS_RUNNING_D3D_FULL_SCREEN, ret=1)
    windows(windll)
    assert screen.exclusive_fullscreen() is False


def test_screen_missing_api_counts_as_not_fullscreen(windows):
    windows(SimpleNamespace())
    assert screen.exclusive_fullscreen() is False


def test_screen_raising_api_counts_as_not_fullscreen(windows):
    def boom(ref):
        raise OSError("no shell")

    windows(SimpleNamespace(shell32=SimpleNamespace(SHQueryUserNotificationState=boom)))
    assert screen.exclusive_fullscreen() is False


# ------------------------------------------------------------------- timeline
def plain(b: bytes) -> bytes:
    return b


@pytest.fixture
def record(monkeypatch, tmp_path):
    """A timeline database in tmp_path without encryption; every Timeline the tool opens is tracked."""
    path = tmp_path / "timeline.db"
    monkeypatch.setattr(timeline, "db_path", lambda: path)
    opened = []
    real = timeline.Timeline

    def make(*a, **kw):
        t = real(path, enc=plain, dec=plain)
        opened.append(t)
        return t

    monkeypatch.setattr(timeline, "Timeline", make)
    seed = real(path, enc=plain, dec=plain)
    yield SimpleNamespace(seed=seed, opened=opened, path=path)
    seed.close()


def run(**kw):
    ctx: Any = SimpleNamespace()
    return TimelineSearch().run(ctx, **kw).text


def test_timeline_off_when_no_database(monkeypatch, tmp_path):
    monkeypatch.setattr(timeline, "db_path", lambda: tmp_path / "missing.db")

    def never(*a, **kw):
        raise AssertionError("must not open a timeline")

    monkeypatch.setattr(timeline, "Timeline", never)
    assert run(action="wipe") == "No timeline records ([timeline] enabled = false)."
    assert not (tmp_path / "missing.db").exists()


def test_timeline_search_finds_and_formats(record):
    record.seed.add("discord.exe", "General", "here is the link https://example.com/x", ts=time.time() - 3600)
    record.seed.add("code.exe", "main.py", "nothing relevant", ts=time.time() - 60)
    out = run(action="search", query="LINK example")
    assert "discord.exe" in out and "General" in out and "code.exe" not in out
    assert all(t._closed for t in record.opened)


def test_timeline_search_without_matches(record):
    record.seed.add("code.exe", "main.py", "hello", ts=time.time())
    assert run(action="search", query="discord") == "Nothing found in the timeline."


@pytest.mark.parametrize("query", ["", "   "])
def test_timeline_search_needs_query_and_still_closes(record, query):
    with pytest.raises(ToolError, match="search needs query"):
        run(action="search", query=query)
    assert len(record.opened) == 1 and record.opened[0]._closed


@pytest.mark.parametrize("days", [0, None])
def test_timeline_days_default_to_thirty(record, days):
    record.seed.add("a.exe", "old", "needle twenty", ts=time.time() - 20 * 86400)
    record.seed.add("b.exe", "older", "needle forty", ts=time.time() - 40 * 86400)
    out = run(action="search", query="needle", days=days)
    assert "a.exe" in out and "b.exe" not in out


def test_timeline_days_limit_the_window(record):
    record.seed.add("a.exe", "recent", "needle", ts=time.time() - 3600)
    record.seed.add("b.exe", "two days", "needle", ts=time.time() - 2 * 86400)
    out = run(action="search", query="needle", days="1")
    assert "a.exe" in out and "b.exe" not in out


def test_timeline_wipe_reports_count(record):
    for i in range(3):
        record.seed.add("a.exe", "t", f"text {i}", ts=time.time())
    assert run(action="wipe") == "Timeline deleted (3 records)."
    assert record.seed.count() == 0
    assert record.opened[0]._closed


def test_timeline_closes_even_when_search_fails(record, monkeypatch):
    monkeypatch.setattr(timeline, "fmt", lambda rows: (_ for _ in ()).throw(RuntimeError("bad")))
    with pytest.raises(RuntimeError):
        run(action="search", query="x")
    assert record.opened[0]._closed


def test_timeline_tool_registered():
    assert [t.name for t in timelinetool.TOOLS] == ["timeline"]
    assert TimelineSearch.parameters["required"] == ["action"]
    assert TimelineSearch.parameters["properties"]["action"]["enum"] == ["search", "wipe"]


# ------------------------------------------------------------------------ now
def test_now_describes_a_snapshot_from_the_shared_store(monkeypatch):
    store = object()
    seen = {}

    def snapshot(st):
        seen["store"] = st
        return "SNAP"

    monkeypatch.setattr(now, "snapshot", snapshot)
    monkeypatch.setattr(now, "describe", lambda s: f"described {s}")
    ctx: Any = SimpleNamespace(state={"core_store": store})
    assert NowState().run(ctx).text == "described SNAP"
    assert seen["store"] is store


def test_now_opens_the_store_once(monkeypatch):
    made = []

    class FakeStore:
        def __init__(self):
            made.append(self)

    import alice.core.store as store_mod

    monkeypatch.setattr(store_mod, "Store", FakeStore)
    monkeypatch.setattr(now, "snapshot", lambda st: st)
    monkeypatch.setattr(now, "describe", lambda s: type(s).__name__)
    ctx: Any = SimpleNamespace(state={})
    assert NowState().run(ctx).text == "FakeStore"
    assert NowState().run(ctx).text == "FakeStore"
    assert len(made) == 1 and ctx.state["core_store"] is made[0]
    assert tools_core._store(ctx) is made[0]


def test_now_tool_shape():
    t = NowState()
    assert [x.name for x in nowtool.TOOLS] == ["now"]
    assert t.risk == READ and t.parallel_safe is False
    assert t.parameters["properties"] == {} and t.parameters.get("required", []) == []
