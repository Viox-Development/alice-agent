"""Who keeps a place when the server is full (alice/account/webapps.py), with a runner and a clock of the test's own."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

import pytest

from alice import cloud, hosts
from alice.account import webapps


class Runner:
    def __init__(self):
        self.on, self.said = set(), {}

    def start(self, account, given):
        self.on.add(account)
        return Path(account), "key"

    def alive(self, account):
        return account in self.on

    def stop(self, account):
        self.on.discard(account)

    remove = stop

    def close(self):
        pass


class Place:
    def __init__(self, tmp_path, monkeypatch, most=2):
        self.now, self.runner, self.root, self.tabs = 10_000.0, Runner(), tmp_path, {}
        monkeypatch.setattr(webapps.App, "ask", lambda app, target, timeout=None: self.runner.said.get(app.account, {}))
        self.apps = webapps.WebApps(tmp_path, most, runner=self.runner, clock=lambda: self.now, log=lambda line: None,
                                    allowed=lambda account: not hosts.is_limited(account, tmp_path))

    def add(self, *names, allowed=False):
        for name in names:
            cloud.add_account(name, self.root)
            if not allowed:
                hosts.limited_marker(name, self.root).parent.mkdir(parents=True, exist_ok=True)
                hosts.limited_marker(name, self.root).write_text("", encoding="utf-8")

    def open(self, name):
        """Its page, and the tab that stays."""
        self.apps.wake(name)
        self.tabs[name] = ExitStack()
        self.tabs[name].enter_context(self.apps.use(name))

    def close(self, name):
        self.tabs.pop(name).close()

    def act(self, name):
        with self.apps.use(name, did=True):
            pass

    def later(self, seconds):
        self.now += seconds


@pytest.fixture
def place(tmp_path, monkeypatch):
    p = Place(tmp_path, monkeypatch)
    yield p
    for name in list(p.tabs):
        p.close(name)


A, B, C, D = (f"acc_{x * 20}" for x in "abcd")


def test_an_open_tab_alone_keeps_no_place_from_others(place):
    place.add(A, B, C)
    place.open(A), place.open(B)
    place.later(webapps.QUIET - 1)
    with pytest.raises(webapps.Full):
        place.open(C)
    place.act(B)
    place.later(2)
    place.open(C)  # A's person did nothing for half an hour, B's did
    assert place.apps.running() == [B, C]
    with pytest.raises(webapps.GaveWay):  # A's tab comes back by itself: it is told why, and pushes nobody out
        place.apps.wake(A)
    place.later(webapps.QUIET - 1)
    with pytest.raises(webapps.GaveWay):
        place.apps.wake(A)
    place.later(2)
    place.open(A)
    assert A in place.apps.running()


def test_somebody_who_works_keeps_the_place_for_a_whole_turn(place):
    place.add(A, B, C)
    place.open(A)
    place.later(1300)
    place.open(B)
    place.runner.said[A] = {"busy": True}
    for _ in range(int(webapps.TURN // 1200) - 2):
        place.later(1200)
        place.act(A), place.act(B)
        with pytest.raises(webapps.Full) as told:
            place.open(C)
        assert told.type is webapps.Full
    place.later(1200)
    place.act(A), place.act(B)
    place.open(C)  # A is still at work, but its turn is over; B's isn't
    assert place.apps.running() == [B, C]


def test_an_allowed_account_gets_a_place_soon_and_never_gives_it_to_one_that_isnt(place):
    place.add(A, B)
    place.add(C, D, allowed=True)
    place.open(A), place.open(B)
    place.later(webapps.QUIET)
    place.act(A), place.act(B)
    place.open(C), place.open(D)
    assert place.apps.running() == [C, D]
    place.later(webapps.LONGEST)
    for name in (C, D):
        place.close(name)
    place.later(webapps.AWAY)
    with pytest.raises(webapps.Full):  # not even one that is idle, until it is stopped for being idle
        place.open(A)
    assert place.apps.running() == [C, D]


def test_allowed_accounts_stop_each_other_only_when_idle(place):
    place.add(A, B, C, allowed=True)
    place.open(A), place.open(B)
    place.later(webapps.LONGEST)
    with pytest.raises(webapps.Full):
        place.open(C)
    place.close(A)
    place.later(webapps.AWAY)
    place.open(C)
    assert place.apps.running() == [B, C]


def test_a_restart_begins_no_new_turn(place):
    place.add(A, B, C)
    place.open(A)
    place.later(120)
    place.open(B)
    place.later(webapps.TURN - 180)
    place.act(B)
    place.close(A)
    place.apps.restart(A, sure=True)
    place.open(A)
    place.later(60)
    place.act(A), place.act(B)
    place.open(C)
    assert place.apps.running() == [B, C]


def test_one_that_could_not_be_stopped_keeps_its_place_until_it_is(place):
    place.add(A, B, C, allowed=True)
    place.open(A)
    place.open(B)
    place.close(A)
    stop = place.runner.stop

    def fail(account):
        if account == A:
            raise webapps.Down("the helper didn't answer")
        stop(account)

    place.runner.stop = fail
    place.later(webapps.AWAY + 1)
    with pytest.raises(webapps.Full):
        place.act(C)
    assert place.runner.on == {A, B}
    place.runner.stop = stop
    place.apps.look()
    assert place.runner.on == {B}
    place.act(C)
    assert place.runner.on == {B, C}
