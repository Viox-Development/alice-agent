"""Now-playing watchers started by a test are stopped when it ends, so their polls can't reach the next test."""

from __future__ import annotations

import threading
import time

from alice.extras import nowplaying
from tests.conftest import stopping_nowplaying_watchers


def _alive() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "alice-nowplaying" and t.is_alive()]


def test_watchers_started_in_the_block_are_stopped_and_joined():
    reads: list[float] = []
    before = set(_alive())
    with stopping_nowplaying_watchers() as started:
        w = nowplaying.Watcher(lambda n: None, every=0.01, read=lambda: reads.append(time.monotonic()) or None)
        assert w.start() is w and started == [w]
        deadline = time.monotonic() + 5
        while not reads and time.monotonic() < deadline:
            time.sleep(0.01)
        assert reads, "the watcher should poll while the block runs"
    assert w._stop.is_set()
    assert set(_alive()) <= before
    count = len(reads)
    time.sleep(0.1)
    assert len(reads) == count  # no more polls after the block


def test_the_real_start_is_put_back():
    real = nowplaying.Watcher.start
    with stopping_nowplaying_watchers():
        assert nowplaying.Watcher.start is not real
    assert nowplaying.Watcher.start is real

