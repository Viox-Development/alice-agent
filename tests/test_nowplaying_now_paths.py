"""The Windows media session lookup, the now-playing watcher's error back-off, and an after-midnight "today"."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import types
from datetime import datetime

import pytest

from alice.core.store import Store
from alice.extras import nowplaying
from alice.extras.nowplaying import _playerctl  # the real one: conftest.py fakes it


def test_session_asks_windows_for_the_current_media_session(monkeypatch):
    class Manager:
        @staticmethod
        async def request_async():
            return types.SimpleNamespace(get_current_session=lambda: "spotify-session")

    names = ["winrt", "winrt.windows", "winrt.windows.media", "winrt.windows.media.control"]
    mods = {n: types.ModuleType(n) for n in names}
    mods["winrt.windows.media.control"].GlobalSystemMediaTransportControlsSessionManager = Manager
    for n, m in mods.items():
        monkeypatch.setitem(sys.modules, n, m)
    assert asyncio.run(nowplaying._session()) == "spotify-session"


def test_watcher_backs_off_after_a_failing_read_and_stops_at_once():
    # Counts the watcher's own waits instead of timing a real sleep, so a slow runner cannot squeeze in an extra
    # read (#1425). The first three waits return at once; the fourth blocks for the full 30 s interval.
    log: list[str] = []
    blocking = threading.Event()

    class Waits(threading.Event):
        def wait(self, timeout=None):
            log.append("wait")
            if log.count("wait") <= 3:
                return self.is_set()
            blocking.set()
            return super().wait(timeout)

    def read():
        log.append("read")
        raise OSError("media service gone")

    w = nowplaying.Watcher(lambda n: None, every=30.0, read=read)
    w._stop = Waits()
    w.start()
    assert blocking.wait(5)
    # a failed read waits a whole extra interval (two waits) before the next poll
    assert log == ["wait", "read", "wait", "wait", "read", "wait"]
    t0 = time.monotonic()
    w.stop()  # stop() must wake the 30 s back-off: it used to sleep through it with time.sleep
    threads = [t for t in threading.enumerate() if t.name == "alice-nowplaying"]
    for t in threads:
        t.join(5)
    assert time.monotonic() - t0 < 2 and not any(t.is_alive() for t in threads)


def test_snapshot_before_six_in_the_morning_counts_last_evenings_flights_as_today():
    from alice.now import snapshot

    now = datetime(2026, 10, 9, 2, 0).timestamp()  # 02:00: the "day" began at 06:00 yesterday
    flights = [{"start_wall": datetime(2026, 10, 8, 23, 0).timestamp(), "duration_s": 600,
                "end_wall": datetime(2026, 10, 8, 23, 10).timestamp()},
               {"start_wall": datetime(2026, 10, 8, 5, 0).timestamp(), "duration_s": 300,
                "end_wall": datetime(2026, 10, 8, 5, 5).timestamp()}]
    snap = snapshot(Store(":memory:"), now=now, flights=flights, state={})
    assert snap.flights_today == 1 and snap.avg_min_today == 10


# ------------------------------------------------------------------ the sleep timer pauses, and starts nothing (#1877)
class Player:
    def __init__(self, status, works=True):
        self.status, self.works, self.paused = status, works, 0

    def get_playback_info(self):
        return types.SimpleNamespace(playback_status=self.status)

    async def try_pause_async(self):
        self.paused += 1
        if self.works is None:
            raise OSError("closed")
        return self.works


def _timer_ends(monkeypatch, platform: str) -> list[str]:
    """Run what the sleep timer runs; the media keys it pressed."""
    from alice.extras import media

    pressed: list[str] = []
    timers: list = []
    monkeypatch.setattr(media, "key", lambda action, times=1: pressed.append(action) or "ok")
    monkeypatch.setattr(media.threading, "Timer", lambda secs, fn: timers.append(fn) or types.SimpleNamespace(
        start=lambda: None, cancel=lambda: None))
    monkeypatch.setattr(media, "_timers", {})
    monkeypatch.setattr(sys, "platform", platform)
    media.pause_in(1)
    timers[0]()
    return pressed


PLAYING, PAUSED = 4, 5


@pytest.mark.parametrize("players, asked, keys", [
    ([(PAUSED, True)], [0], []),  # stopped by hand meanwhile
    ([(PAUSED, True), (PLAYING, True)], [0, 1], []),
    ([(PLAYING, True), (PLAYING, None)], [1, 1], []),  # the key could start the first again
    ([(PLAYING, False)], [1], ["play_pause"]),
    ([], [], ["play_pause"]),  # Windows knows of no player: as before
])
def test_the_sleep_timer_on_windows(monkeypatch, players, asked, keys):
    made = [Player(*p) for p in players]

    async def manager():
        return types.SimpleNamespace(get_sessions=lambda: made)

    monkeypatch.setattr(nowplaying, "_manager", manager, raising=False)
    assert _timer_ends(monkeypatch, "win32") == keys and [p.paused for p in made] == asked


def test_the_sleep_timer_without_the_windows_package_presses_the_key(monkeypatch):
    async def manager():
        raise ImportError("winrt")

    monkeypatch.setattr(nowplaying, "_manager", manager, raising=False)
    assert _timer_ends(monkeypatch, "win32") == ["play_pause"]


@pytest.mark.parametrize("states, paused, keys", [
    ({"Spotify": "paused"}, [], []), ({"Spotify": "paused", "Music": "playing"}, ["Music"], []),
    ({}, [], ["play_pause"]),  # another app may play, and only the key reaches it
])
def test_the_sleep_timer_on_a_mac(monkeypatch, states, paused, keys):
    told = []

    def osascript(script):
        app = script.split('"')[1]
        if script.endswith("to pause"):
            told.append(app)
            return ""
        return states.get(app, "") + "\n"

    monkeypatch.setattr(nowplaying, "_osascript", osascript)
    assert _timer_ends(monkeypatch, "darwin") == keys and told == paused


@pytest.mark.parametrize("there, keys", [("/usr/bin/playerctl", []), (None, ["play_pause"])])
def test_the_sleep_timer_on_linux(monkeypatch, there, keys):
    ran = []
    monkeypatch.setattr(nowplaying, "_playerctl", _playerctl)
    monkeypatch.setattr(nowplaying.shutil, "which", lambda name: there)
    monkeypatch.setattr(nowplaying.subprocess, "run", lambda cmd, **kw: ran.append(cmd[1:]) or types.SimpleNamespace(
        returncode=1, stdout=""))  # 1: no player at all
    assert _timer_ends(monkeypatch, "linux") == keys and ran == ([["-a", "pause"]] if there else [])
