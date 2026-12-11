"""Phone app lock and sleep buttons on macOS: alice.home.pc can lock (and sleep) a Mac since the macOS backends
(#429), but the phone backend still refused anything that was not Windows or Linux."""

from __future__ import annotations

import sys

import pytest

from alice.app import remote
from alice.home import pc


@pytest.fixture
def mac(monkeypatch):
    calls = []
    monkeypatch.setattr(remote, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(pc, "lock", lambda: calls.append("lock") or "computer locked")
    monkeypatch.setattr(pc, "suspend", lambda: calls.append("sleep") or "going to sleep")
    return calls


def test_lock_from_the_phone_on_macos(mac):
    assert remote.action({"action": "lock"}) == "computer locked"
    assert mac == ["lock"]


def test_sleep_from_the_phone_on_macos(mac):
    assert remote.action({"action": "sleep"}) == "going to sleep"
    assert mac == ["sleep"]


def test_macos_failure_becomes_a_phone_message(mac, monkeypatch):
    def fails():
        raise RuntimeError("could not start sleep")

    monkeypatch.setattr(pc, "suspend", fails)
    with pytest.raises(ValueError, match="could not start sleep"):
        remote.action({"action": "sleep"})


def test_other_systems_are_still_refused(monkeypatch):
    called = []
    monkeypatch.setattr(remote, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "freebsd14")
    monkeypatch.setattr(pc, "lock", lambda: called.append(1) or "locked")
    with pytest.raises(ValueError, match="only on Windows, macOS and Linux"):
        remote.action({"action": "lock"})
    assert called == []
