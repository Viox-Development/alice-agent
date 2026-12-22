"""A thread that outlives its test does not meddle with the next one (tests/conftest.py, #1682)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def old_thread(tmp_path_factory):
    """Running before the test begins, as one that an earlier test forgot."""
    go, end, ticks = threading.Event(), threading.Event(), []
    state = tmp_path_factory.mktemp("old") / "state"

    def run() -> None:
        go.wait(60)
        while not end.is_set():
            ticks.append(time.monotonic())
            state.with_suffix(".tmp").write_text("x", encoding="utf-8")
            os.replace(state.with_suffix(".tmp"), state)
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


def test_a_file_that_must_fail_is_this_tests_own(old_thread, monkeypatch, tmp_path):
    """What test_save_state_retries_permission_error stumbled over: the old thread saved a file of its own."""
    go, ticks = old_thread
    go.set()
    seen = []
    monkeypatch.setattr(os, "replace", lambda *a: seen.append(threading.current_thread().name))
    monkeypatch.setattr(Path, "write_text", lambda self, *a, **kw: seen.append(self.name))
    n, until = len(ticks), time.monotonic() + 10
    while len(ticks) < n + 3 and time.monotonic() < until:
        time.sleep(0.01)
    os.replace("a", "b")
    (tmp_path / "mine").write_text("x")
    assert seen == [threading.current_thread().name, "mine"]
    assert len(ticks) >= n + 3, "the old one still saves"


def test_a_second_fake_over_the_first_and_undo(old_thread, monkeypatch):
    real = os.replace
    with monkeypatch.context() as m:
        m.setattr(os, "replace", lambda *a: 1)
        assert os.replace() == 1
        m.setattr(os, "replace", lambda *a: 2)
        assert os.replace() == 2 and os.replace.replaces is real
    assert os.replace is real


def test_the_real_ones_are_back():
    assert not hasattr(time.sleep, "replaces") and not hasattr(time.monotonic, "replaces")
