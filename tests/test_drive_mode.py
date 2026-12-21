"""Drive mode (alice/modes/drive.py, issue #1375): opt-in, speed profiles, and the user taking over stops ALICE."""

from __future__ import annotations

import time

import pytest

from alice.modes import drive
from alice.modes.drive import DriveExecutor, DriveNotAllowed, InjectedInputTag, UserTakeover, UserTakeoverMonitor
from alice.safety import killswitch
from tests.conftest import make_config


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Ctx:
    def __init__(self, **computer_use):
        self.config = make_config({})
        self.config.data["drive"] = {**self.config.data.get("drive", {}), **computer_use}
        self.state: dict = {}


class FakeKeys:
    """pyautogui as far as an abort uses it: what went up."""

    def __init__(self):
        self.up: list[str] = []

    def keyUp(self, key):
        self.up.append(key)

    def mouseUp(self, button="left"):
        self.up.append("mouse:" + button)


@pytest.fixture
def ks(monkeypatch):
    fake = FakeKeys()
    monkeypatch.setattr(killswitch, "_pyautogui", lambda: fake)
    killswitch.global_kill_switch.reset()
    yield fake
    killswitch.global_kill_switch.reset()
    killswitch.held_tracker.release_all(fake)


def armed(**kw):
    clock = Clock()
    taken: list[str] = []
    m = UserTakeoverMonitor(on_takeover=lambda: taken.append("stop"), clock=clock, tag=InjectedInputTag(clock=clock),
                            **kw)
    m.arm((500, 500))
    return m, clock, taken


def test_alices_own_events_and_drift_never_count():
    m, clock, taken = armed(tolerance_px=8)
    assert not m.mouse(900, 900, injected=True)  # the OS marks it injected: ALICE's own glide
    assert m.anchor == (900, 900)  # and the pointer is hers to leave there
    with m.tag.ours():
        assert not m.mouse(100, 100) and not m.key("a") and not m.click()
    clock.t += 0.1
    assert not m.mouse(140, 100)  # the last events of her own glide arrive a moment late
    clock.t += 1
    assert not m.mouse(144, 103)  # a head pointer's drift from where ALICE left it, within the tolerance
    assert taken == [] and not m.taken


def test_a_deliberate_move_click_or_key_takes_over_once():
    for event in (lambda m: m.mouse(530, 500), lambda m: m.click(), lambda m: m.key("a")):
        m, clock, taken = armed(tolerance_px=8)
        assert event(m) is True
        assert m.taken and taken == ["stop"]
        assert not m.mouse(0, 0) and not m.key("b")  # once: nothing more to stop
        assert taken == ["stop"]


def test_an_unarmed_monitor_ignores_the_user():
    m, clock, taken = armed()
    clock.t += drive.ARM_SECONDS + 1  # ALICE has not driven for a while: the mouse is the user's
    assert not m.mouse(0, 0) and not m.key("x") and taken == []
    m.arm((0, 0))
    assert m.mouse(50, 50) and taken == ["stop"]
    m.reset()  # the user's next message
    assert not m.taken


def test_takeover_mid_task_stops_within_50_ms_and_lifts_held_keys(ks):
    """The issue's scenario: a Drive task, the user moves the mouse mid-step, the task stops, no modifier stays held,
    and no later step runs."""
    m = UserTakeoverMonitor(tolerance_px=8)
    ctx = Ctx(on_takeover="stop")  # a pause is tested in test_live_takeover_pause.py
    ex = DriveExecutor(ctx, m)
    done: list[str] = []
    stopped: list[float] = []
    monkeypatch_abort = lambda: (drive._abort_all(), stopped.append(time.monotonic()))  # noqa: E731

    def step_with_shift():
        m.on_takeover = monkeypatch_abort  # before_input has just chosen the stop; record when it ran
        killswitch.held_tracker.track_key_down("shift")  # a step holds shift down (a shift+click selection)
        done.append("step 1")
        moved = time.monotonic()
        m.tag._depth -= 1  # the step is between two of its own inputs: the user's move is physical
        try:
            assert m.mouse(m.anchor[0] + 200, m.anchor[1] + 120) is True
        finally:
            m.tag._depth += 1
        return moved

    m.arm((400, 300))
    moved = ex.step(step_with_shift)
    assert stopped and stopped[0] - moved <= 0.05
    assert killswitch.global_kill_switch.aborted  # the loops stop on the same abort as the double Esc
    assert killswitch.held_tracker.held_keys == () and "shift" in ks.up
    with pytest.raises(UserTakeover):
        ex.step(lambda: done.append("step 2"))
    assert done == ["step 1"] and ex.done == 1


def test_drive_mode_refuses_when_it_is_off_in_the_settings(monkeypatch, tmp_path):
    from alice.tools import computer
    from alice.tools.base import ToolContext

    calls: list[str] = []

    class Pg:
        def __getattr__(self, name):
            return lambda *a, **k: calls.append(name) or (0, 0)

    monkeypatch.setattr(computer, "_pyautogui", lambda: Pg())
    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.config.data.setdefault("drive", {})["allow_drive_mode"] = False
    with pytest.raises(DriveNotAllowed):
        computer.Computer().run(ctx, action="click", x=10, y=10)
    with pytest.raises(DriveNotAllowed):
        computer.Computer().run(ctx, action="type", text="hi")
    assert calls == []
    with pytest.raises(DriveNotAllowed):
        drive.before_input(ctx)
    # looking still works, and Guide mode is not Drive: its own gate decides there
    assert computer.Computer().run(ctx, action="wait", seconds=0).is_error is False
    ctx.state["execution_mode"] = "guide"
    with drive.driving(ctx):
        pass


def test_a_user_takeover_refuses_the_next_computer_action(monkeypatch, tmp_path, ks):
    from alice.tools import computer
    from alice.tools.base import ToolContext

    monkeypatch.setattr(drive, "_pointer", lambda m=None: (10.0, 10.0))
    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.config.data.setdefault("drive", {})["on_takeover"] = "stop"
    drive.before_input(ctx)
    assert drive.monitor.armed
    drive.monitor.key("a")  # the user types
    assert drive.monitor.taken
    with pytest.raises(UserTakeover):
        computer.Computer().run(ctx, action="key", keys="enter")
    drive.new_turn()
    assert not drive.monitor.taken


def test_speed_profiles(monkeypatch, tmp_path):
    from alice.hud import views
    from alice.tools import computer
    from alice.tools.base import ToolContext

    assert drive.speed(Ctx(speed="deliberate").config) == drive.SPEED_PROFILES["deliberate"]
    assert drive.speed(Ctx(speed="Fast").config) == drive.SPEED_PROFILES["fast"]
    assert drive.speed(Ctx(speed="warp").config) == drive.SPEED_PROFILES["balanced"]
    assert drive.SPEED_PROFILES["balanced"] == drive.SpeedProfile(views.CLICK_PREVIEW, 0.01)  # what it did before
    assert drive.tolerance(Ctx(takeover_tolerance="x").config) == drive.DEFAULT_TOLERANCE
    assert drive.tolerance(Ctx(takeover_tolerance=20).config) == 20

    seen: dict = {}

    class Pg:
        def click(self, *a, **k):
            seen["click"] = True

        def position(self):
            return (0, 0)

        def write(self, text, interval=0.0):
            seen["interval"] = interval

    monkeypatch.setattr(computer, "_pyautogui", lambda: Pg())
    monkeypatch.setattr(views, "click_target", lambda x, y, action="click", wait=True, pause=None:
                        seen.__setitem__("pause", pause))
    monkeypatch.setattr(computer, "to_real", lambda ctx, x, y: (x, y))
    monkeypatch.setattr(computer, "_screen_signature", lambda monitor: None)
    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    ctx.config.data.setdefault("drive", {})["speed"] = "deliberate"
    computer.Computer().run(ctx, action="click", x=5, y=5)
    computer.Computer().run(ctx, action="type", text="abc")
    assert seen == {"pause": 0.8, "click": True, "interval": 0.06}
