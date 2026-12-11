"""Phone app sleep button on Windows: SetSuspendState returns 0 when Windows refuses to sleep, and the phone used
to say "going to sleep" anyway while the computer stayed on (alice.home.pc.suspend already checks it)."""

from __future__ import annotations

import ctypes
import types

import pytest

from alice.app import remote


@pytest.fixture
def suspend(monkeypatch):
    state = {"result": 1, "calls": 0}

    def set_suspend_state(*args):
        state["calls"] += 1
        return state["result"]

    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(
        powrprof=types.SimpleNamespace(SetSuspendState=set_suspend_state)), raising=False)
    monkeypatch.setattr(remote, "IS_WIN", True)
    return state


def test_refused_sleep_is_reported_to_the_phone(suspend):
    suspend["result"] = 0
    with pytest.raises(ValueError, match="Windows refused the sleep request"):
        remote.action({"action": "sleep"})
    assert suspend["calls"] == 1


def test_accepted_sleep_still_says_so(suspend):
    assert remote.action({"action": "sleep"}) == "going to sleep"
