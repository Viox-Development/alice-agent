"""The Windows media session lookup, the now-playing watcher's error back-off, and an after-midnight "today"."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import types
from datetime import datetime

from alice.core.store import Store
from alice.extras import nowplaying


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
    reads, failed = [], threading.Event()

    def read():
        reads.append(time.monotonic())
        failed.set()
        raise OSError("media service gone")

    w = nowplaying.Watcher(lambda n: None, every=0.05, read=read).start()
    assert failed.wait(5)
    time.sleep(0.12)  # one failed read waits a whole extra interval before the next poll
    assert 1 <= len(reads) <= 2
    w.every = 30.0  # stop() must wake the back-off: it used to sleep through it with time.sleep
    t0 = time.monotonic()
    w.stop()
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
