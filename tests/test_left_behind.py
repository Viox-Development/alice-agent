"""A thread that outlives its test does not meddle with the next one (tests/conftest.py, #1682)."""

from __future__ import annotations

import threading
import time

import pytest


@pytest.fixture(scope="module")
def old_thread():
    """Running before the test begins, as one that an earlier test forgot."""
    go, end, ticks = threading.Event(), threading.Event(), []

    def run() -> None:
        go.wait(60)
        while not end.is_set():
            ticks.append(time.monotonic())
            time.sleep(0.01)

    t = threading.Thread(target=run, daemon=True, name="left-behind")
    t.start()
    yield go, ticks
    end.set()
    go.set()
    t.join(5)


def test_a_fake_clock_and_fake_sleeps_are_this_tests_own(old_thread, monkeypatch):
    go, ticks = old_thread
    slept: list[float] = []
    clock = iter(range(100))
    monkeypatch.setattr(time, "sleep", slept.append)
    monkeypatch.setattr("time.monotonic", lambda: next(clock))
    go.set()
    until = time.perf_counter() + 10
    while len(ticks) < 3 and time.perf_counter() < until:
        threading.Event().wait(0.01)
    time.sleep(5)
    mine = threading.Thread(target=lambda: time.sleep(7))  # one that this test starts is this test's
    mine.start()
    mine.join()
    assert slept == [5, 7]
    assert len(ticks) >= 3 and ticks[0] != 0, "the old one still sleeps, by the real clock"


def test_the_real_ones_are_back():
    assert not hasattr(time.sleep, "fake") and not hasattr(time.monotonic, "fake")
