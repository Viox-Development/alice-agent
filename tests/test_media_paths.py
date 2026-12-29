"""Windows key presses and the shutdown message (alice/extras/media.py)."""

from __future__ import annotations

import ctypes
import types

import pytest

from alice.extras import media
from alice.extras.media import _press  # the real one: conftest.py fakes it for every test


def test_press_sends_key_down_and_up_each_time(monkeypatch):
    events, sleeps = [], []
    fake_user32 = types.SimpleNamespace(keybd_event=lambda *a: events.append(a))
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=fake_user32), raising=False)
    monkeypatch.setattr(media.time, "sleep", sleeps.append)
    _press(0xB3, 2)
    assert events == [(0xB3, 0, 0, 0), (0xB3, 0, 2, 0)] * 2
    assert sleeps == [0.01, 0.01]


def test_press_zero_times_does_nothing(monkeypatch):
    events = []
    fake_user32 = types.SimpleNamespace(keybd_event=lambda *a: events.append(a))
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=fake_user32), raising=False)
    _press(0xAF, 0)
    assert events == []


@pytest.fixture
def runs(monkeypatch):
    calls = []
    monkeypatch.setattr(media, "_run", lambda cmd: calls.append(cmd) or True)
    return calls


@pytest.mark.parametrize("minutes, arg, said", [(0, "+1", "1"), (2.6, "+3", "3"), (0.2, "+1", "1"), (30, "+30", "30")])
def test_shutdown_message_on_linux_says_the_minutes_that_were_set(monkeypatch, runs, minutes, arg, said):
    monkeypatch.setattr(media.sys, "platform", "linux")
    assert media.shutdown_in(minutes) == f"the computer will shut down in {said} min"
    assert runs == [["shutdown", "-h", arg]]


@pytest.mark.parametrize("minutes, secs, said", [(1.5, "90", "1.5"), (-3, "0", "0"), (0.25, "15", "0.25")])
def test_shutdown_message_on_windows_matches_the_timer(monkeypatch, runs, minutes, secs, said):
    monkeypatch.setattr(media.sys, "platform", "win32")
    assert media.shutdown_in(minutes) == f"the computer will shut down in {said} min"
    assert runs == [["shutdown", "/s", "/t", secs]]
