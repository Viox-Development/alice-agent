"""Live screen on the phone: the short capture cache must not hand one monitor's image to a phone that asked for
another (two phones watching different screens, or one phone switching screens right after a frame)."""

from __future__ import annotations

import sys
import types

import pytest

from alice.app import remote


@pytest.fixture
def grabs(monkeypatch):
    seen = []

    class Shot:
        size = (4, 2)
        bgra = bytes(4 * 4 * 2)

    class FakeMSS:
        monitors = [{"id": 0}, {"id": 1}, {"id": 2}]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, mon):
            seen.append(mon["id"])
            return Shot()

    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(mss=FakeMSS))
    for key, value in (("at", 0.0), ("jpg", b"")):
        monkeypatch.setitem(remote._screen_cache, key, value)
    return seen


def test_second_monitor_right_after_the_first_is_captured(grabs):
    remote.screen_jpeg(1)
    remote.screen_jpeg(2)  # within SCREEN_MIN_GAP
    assert grabs == [1, 2]


def test_same_monitor_within_the_gap_still_uses_the_cache(grabs):
    first = remote.screen_jpeg(2)
    assert remote.screen_jpeg(2) is first
    assert grabs == [2]
