"""The timeline tool's day count: a usable window always, and a clear error for a value that is not a number."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from alice import timeline
from alice.tools.base import ToolError
from alice.tools.timelinetool import TimelineSearch


def plain(b: bytes) -> bytes:
    return b


@pytest.fixture
def record(monkeypatch, tmp_path):
    path = tmp_path / "timeline.db"
    monkeypatch.setattr(timeline, "db_path", lambda: path)
    real = timeline.Timeline
    opened = []

    def make(*a, **kw):
        opened.append(real(path, enc=plain, dec=plain))
        return opened[-1]

    monkeypatch.setattr(timeline, "Timeline", make)
    seed = real(path, enc=plain, dec=plain)
    seed.add("a.exe", "yesterday", "needle", ts=time.time() - 86400)
    seed.add("b.exe", "last month", "needle", ts=time.time() - 25 * 86400)
    yield opened
    seed.close()


def search(days: Any) -> str:
    ctx: Any = SimpleNamespace()
    return TimelineSearch().run(ctx, action="search", query="needle", days=days).text


@pytest.mark.parametrize("days", [-1, -7.5, "-3", float("nan"), float("-inf"), "0", ""])
def test_unusable_window_falls_back_to_thirty_days(record, days):
    out = search(days)
    assert "a.exe" in out and "b.exe" in out


@pytest.mark.parametrize("days", ["abc", [3], {"n": 3}])
def test_non_number_is_a_clear_error_and_closes(record, days):
    with pytest.raises(ToolError, match="days must be a number"):
        search(days)
    assert record and all(t._closed for t in record)


@pytest.mark.parametrize(("value", "want"), [(None, 30.0), (0, 30.0), (2, 2.0), ("7", 7.0), (0.5, 0.5),
                                            (-2, 30.0), (float("inf"), 30.0)])
def test_days_helper(value, want):
    from alice.tools.timelinetool import _days

    assert _days(value) == want


def test_positive_window_still_limits(record):
    out = search(2)
    assert "a.exe" in out and "b.exe" not in out
