"""monitor with once=false: matches held back for the next batch must not be lost when the watch ends."""

from __future__ import annotations

import re
import threading
import time

import pytest

from alice.tools import monitor as mon
from alice.tools.monitor import Watcher, _loop


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(mon.time, "monotonic", lambda: now[0])
    real = threading.Event.wait
    monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None: real(self, 0))
    return now


def watcher(**kw):
    base = {"id": 9, "kind": "process", "target": "7", "pattern": "fail", "note": "", "deadline": time.time() + 60,
            "once": False}
    base.update(kw)
    return Watcher(**base)


def test_matches_waiting_for_the_batch_are_delivered_when_the_process_ends(clock):
    got = []
    steps = iter([("FAIL one\n", False), ("FAIL two\n", False), ("done\n", True)])
    _loop(watcher(), lambda: next(steps), re.compile("fail", re.I), got.append)
    text = "\n".join(got)
    assert "FAIL one" in text and "FAIL two" in text
    assert "pattern not seen" not in text


def test_matches_waiting_for_the_batch_are_delivered_when_time_runs_out(clock):
    got = []
    w = watcher(kind="file", target="app.log")
    steps = iter([("FAIL one\n", False), ("FAIL two\n", False)])

    def read():
        try:
            return next(steps)
        except StopIteration:
            w.deadline = time.time() - 1
            return "", False

    _loop(w, read, re.compile("fail", re.I), got.append)
    text = "\n".join(got)
    assert "FAIL two" in text and w.state == "time ran out"
    assert "not seen" not in text


def test_without_any_match_the_end_still_says_not_seen(clock):
    got = []
    _loop(watcher(), lambda: ("building\n", True), re.compile("fail", re.I), got.append)
    assert got == ["[Watch #9] process 7: process ended (pattern not seen).\nbuilding"]
