"""A takeover pauses ALICE and she goes on once the user lets go (#1538, ALICE Live; Drive mode is #1375)."""

from __future__ import annotations

import threading

import pytest

from alice.modes import drive
from alice.modes.drive import InjectedInputTag, UserResumed, UserTakeover, UserTakeoverMonitor
from alice.reflex.recovery import FailureKind, classify
from alice.safety import killswitch
from tests.conftest import make_config


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Ctx:
    def __init__(self, **drive_cfg):
        self.config = make_config({})
        self.config.data["drive"] = {**self.config.data.get("drive", {}), **drive_cfg}
        self.state: dict = {}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(drive, "_pointer", lambda m=None: (10.0, 10.0))
    killswitch.global_kill_switch.reset()
    yield
    killswitch.global_kill_switch.reset()


def monitor():
    clock = Clock()
    m = UserTakeoverMonitor(clock=clock, tag=InjectedInputTag(clock=clock))
    m.listen = lambda: True  # no OS listener in a test
    return m, clock


def test_settings_default_to_pause_and_are_bounded():
    assert drive.on_takeover(None) == "pause"
    assert drive.on_takeover(Ctx(on_takeover="stop").config) == "stop"
    assert drive.on_takeover(Ctx(on_takeover="nonsense").config) == "pause"
    assert drive.resume_after(None) == drive.DEFAULT_RESUME_AFTER
    assert drive.resume_after(Ctx(resume_after=0).config) == 0.5
    assert drive.resume_after(Ctx(resume_after=999).config) == 30.0
    assert drive.resume_after(Ctx(resume_after="x").config) == drive.DEFAULT_RESUME_AFTER


def test_a_pausing_takeover_lifts_held_keys_but_does_not_abort(monkeypatch):
    lifted = []
    monkeypatch.setattr(killswitch, "release_all_held", lambda *a: lifted.append(1) or [])
    m, clock = monitor()
    drive.before_input(Ctx(), m)
    assert m.pausing and m.armed
    assert m.mouse(400, 300) is True  # the user moves the mouse
    assert m.paused and lifted == [1]
    assert not killswitch.global_kill_switch.aborted  # nothing stops: ALICE waits


def test_she_waits_while_the_user_moves_and_goes_on_after_they_let_go():
    m, clock = monitor()
    ctx = Ctx(resume_after=2.0)
    drive.before_input(ctx, m)
    m.key("a")
    assert m.paused
    slept = []

    def sleep(dt):
        slept.append(dt)
        clock.t += dt
        if len(slept) == 5:
            m.mouse(700, 700)  # still moving after half a second: the wait starts again from here

    drive.wait_for_user(ctx, m, 2.0, sleep=sleep)
    assert not m.taken
    assert 2.4 <= sum(slept) <= 2.7  # 0.5 s of the user's hand, then 2 s of rest


def test_the_next_input_after_a_pause_is_not_sent_but_looked_again():
    m, clock = monitor()
    ctx = Ctx(resume_after=0.5)
    drive.before_input(ctx, m)
    m.click()
    assert m.paused
    clock.t += 1.0  # the user let go a second ago
    with pytest.raises(UserResumed) as e:
        drive.before_input(ctx, m)
    assert not m.taken and m.armed  # watched again from here
    assert classify(e.value) is FailureKind.STALE_TARGET  # the reflex loop observes again instead of acting


def test_stop_or_the_kill_switch_end_a_pause():
    m, clock = monitor()
    ctx = Ctx()
    drive.before_input(ctx, m)
    m.key("x")
    ctx.state["agent"] = type("A", (), {"cancel": threading.Event()})()
    ctx.state["agent"].cancel.set()  # Stop in ALICE Live
    with pytest.raises(UserTakeover):
        drive.wait_for_user(ctx, m, 2.0, sleep=lambda dt: None)
    ctx.state.pop("agent")
    killswitch.global_kill_switch.trigger_abort("double Esc")
    with pytest.raises(UserTakeover):
        drive.wait_for_user(ctx, m, 2.0, sleep=lambda dt: None)


def test_a_user_who_keeps_control_gets_the_job_back():
    m, clock = monitor()
    ctx = Ctx()
    drive.before_input(ctx, m)
    m.key("x")

    def sleep(dt):
        clock.t += dt
        m.mouse(clock.t, 0)  # never lets go

    with pytest.raises(UserTakeover) as e:
        drive.wait_for_user(ctx, m, 2.0, max_pause=5.0, sleep=sleep)
    assert "kept control" in str(e.value)


def test_stop_setting_still_stops_at_once():
    m, clock = monitor()
    ctx = Ctx(on_takeover="stop")
    drive.before_input(ctx, m)
    assert not m.pausing and m.on_takeover is drive._abort_all
    m.on_takeover = lambda: None
    m.key("x")
    with pytest.raises(UserTakeover):
        drive.before_input(ctx, m)


def test_live_state_says_paused():
    from types import SimpleNamespace

    from alice.app import live

    mon = drive.monitor
    mon.reset()
    try:
        mon.pausing, mon.taken_at, mon.why = True, 1.0, "the mouse moved"
        st = SimpleNamespace(cfg=SimpleNamespace(data={}), ctx=SimpleNamespace(state={}), agent=SimpleNamespace(busy=True),
                             _queued=False)
        snap = live.live_state(st)
        assert snap["taken"] and snap["paused"]
    finally:
        mon.reset()
        mon.pausing = False
