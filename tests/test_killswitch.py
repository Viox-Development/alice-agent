"""The global double-Esc kill switch and the held-input tracker (#1378).

Everything here is a fake: the fake pyautogui only records keyUp/mouseUp calls (the real one would lift keys on the
user's desktop) and the fake poller never reads the keyboard."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.decider import Answer, Decision
from alice.reflex.loop import ReflexLoop
from alice.reflex.observers import Element, Observation
from alice.safety import killswitch
from alice.safety.killswitch import (HeldInputTracker, KillSwitch, abortable_sleep, live_blocked_reason,
                                     mouse_button_held, release_all_held)


class FakePg:
    """Stands in for pyautogui: records every call, touches no real key."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.lock = threading.Lock()

    def _add(self, *call):
        with self.lock:
            self.calls.append(call)

    def keyDown(self, key):  # noqa: N802 - pyautogui's name
        self._add("down", key)

    def keyUp(self, key):  # noqa: N802
        self._add("up", key)

    def mouseDown(self, button="left"):  # noqa: N802
        self._add("mdown", button)

    def mouseUp(self, button="left"):  # noqa: N802
        self._add("mup", button)

    def called(self, *call) -> bool:
        with self.lock:
            return call in self.calls


def _clear_tracker(ht: HeldInputTracker) -> None:
    with ht._lock:  # noqa: SLF001 - a clean slate between tests; release_all would record calls
        ht._held_keys.clear()
        ht._held_mouse_buttons.clear()
        ht._custom_release_callbacks.clear()


@pytest.fixture(autouse=True)
def clean_killswitch(monkeypatch):
    """Every test gets a reset global switch, an empty tracker and a fake pyautogui."""
    pg = FakePg()
    monkeypatch.setattr(killswitch, "_pyautogui", lambda: pg)
    ks = killswitch.global_kill_switch
    ks.reset()
    ks.stop_global_listener()
    ks.problem = ""
    ks._callbacks.clear()  # noqa: SLF001 - a callback left by another test must not run here
    _clear_tracker(killswitch.held_tracker)
    yield pg
    ks.reset()
    ks.stop_global_listener()
    ks.problem = ""
    ks._callbacks.clear()  # noqa: SLF001
    _clear_tracker(killswitch.held_tracker)


# ----------------------------------------------------------------------------------------------- double Esc
def test_single_esc_does_nothing_and_the_pair_must_fit_the_window():
    ks = KillSwitch()
    assert ks.notify_esc(100.0) is False  # first press: waits for its partner
    assert ks.aborted is False
    assert ks.notify_esc(102.5) is False  # 2.5 s later: too late, this one is the first of a new pair
    assert ks.aborted is False
    assert ks.notify_esc(103.0) is True  # 0.5 s after the previous one: fires
    assert ks.aborted is True


def test_trigger_abort_runs_callbacks_and_survives_a_broken_one():
    called: list[str] = []
    ks = KillSwitch(on_abort=lambda: called.append("ctor"))
    ks.register_callback(lambda: called.append("a"))

    def broken():
        raise RuntimeError("this callback is broken")

    ks.register_callback(broken)
    ks.register_callback(lambda: called.append("b"))
    ks.trigger_abort("double Esc")
    assert ks.aborted is True
    assert called == ["ctor", "a", "b"]  # the broken one neither stops the others nor stays in the way
    ks.reset()
    assert ks.aborted is False
    ks.trigger_abort("again")  # after reset the callbacks are still registered
    assert called == ["ctor", "a", "b", "ctor", "a", "b"]
    ks.unregister_callback(broken)


def test_double_esc_aborts_the_loop_and_releases_the_shift_key(clean_killswitch, monkeypatch):
    from alice.tools import computer as computer_mod

    pg = clean_killswitch
    monkeypatch.setattr(computer_mod, "_pyautogui", lambda: pg)
    ks = killswitch.global_kill_switch
    # The hold's wait goes through a counting sleep (#1426): whether the loop stops at once is judged by the slices
    # it starts after the abort, not by wall-clock time, which a busy runner stretches (0.168 s on hosted macOS).
    slices: list[tuple[bool, float]] = []

    def counting_sleep(secs):
        slices.append((ks.aborted, secs))
        time.sleep(secs)

    class Time:
        def __getattr__(self, name):
            return getattr(time, name)

    Time.sleep = staticmethod(counting_sleep)
    monkeypatch.setattr(killswitch, "_REAL_SLEEP", counting_sleep)  # so abortable_sleep slices it like time.sleep
    monkeypatch.setattr(computer_mod, "time", Time())

    def work():
        computer_mod.hold_keys("shift", 10.0)  # Shift held down for 10 s unless something lifts it

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    deadline = time.monotonic() + 2.0
    while not pg.called("down", "shift") and time.monotonic() < deadline:
        time.sleep(0.005)
    assert pg.called("down", "shift"), "hold_keys never pressed the key"
    assert "shift" in killswitch.held_tracker.held_keys

    assert ks.notify_esc() is False  # one Esc: nothing happens
    time.sleep(0.3)
    assert ks.notify_esc() is True  # 300 ms later the second Esc fires
    assert ks.aborted is True
    worker.join(timeout=5.0)
    assert not worker.is_alive(), "the loop kept running after the double Esc"
    assert slices and all(secs <= 0.02 for _, secs in slices), "the wait was not cut into short slices"
    # At most the slice that began as the flag was set; the loop checks the flag before every further slice.
    after = sum(1 for aborted, _ in slices if aborted)
    assert after <= 1, f"the loop slept {after} more slices after the abort"
    assert pg.called("up", "shift"), "Shift was never released"
    assert killswitch.held_tracker.held_keys == ()
    assert ks.aborted is True  # the flag stays until reset(), so the next loop check still sees it


def test_held_inputs_are_all_released_in_reverse_order():
    ht = HeldInputTracker()
    pg = FakePg()
    for key in ("ctrl", "shift", "alt", "win"):
        ht.track_key_down(key)
    ht.track_mouse_down("left")
    ht.track_mouse_down("right")
    seen: list[str] = []
    ht.register_callback(lambda: seen.append("first"))

    def broken():
        raise RuntimeError("cannot lift this one")

    ht.register_callback(broken)
    ht.register_callback(lambda: seen.append("last"))

    released = ht.release_all(pg)
    # every key and button goes up; the callbacks report only the ones that ran (the broken one is logged instead)
    assert released == ["key:win", "key:alt", "key:shift", "key:ctrl", "mouse:right", "mouse:left",
                        "callback", "callback"]
    assert [c for c in pg.calls if c[0] == "up"] == [("up", "win"), ("up", "alt"), ("up", "shift"), ("up", "ctrl")]
    assert [c for c in pg.calls if c[0] == "mup"] == [("mup", "right"), ("mup", "left")]
    assert seen == ["first", "last"]  # the broken callback did not keep the last one from running
    assert ht.held_keys == () and ht.held_mouse_buttons == ()
    assert ht.release_all(pg) == []  # nothing twice


def test_a_failing_key_up_does_not_leave_the_other_keys_down():
    class PickyPg(FakePg):
        def keyUp(self, key):  # noqa: N802
            if key == "shift":
                raise RuntimeError("stuck")
            super().keyUp(key)

    ht = HeldInputTracker()
    pg = PickyPg()
    for key in ("ctrl", "shift", "alt"):
        ht.track_key_down(key)
    assert ht.release_all(pg) == ["key:alt", "key:ctrl"]
    assert ht.held_keys == ()


def test_no_pyautogui_means_nothing_is_left_in_the_tracker(monkeypatch):
    def no_pyautogui():
        raise RuntimeError("no pyautogui on this machine")

    monkeypatch.setattr(killswitch, "_pyautogui", no_pyautogui)
    ht = HeldInputTracker()
    ht.track_key_down("shift")
    assert ht.release_all() == []
    assert ht.held_keys == ()  # not retried at some random later moment


def test_mouse_button_is_held_only_while_the_drag_runs():
    ht = killswitch.held_tracker
    with mouse_button_held("left"):
        assert ht.held_mouse_buttons == ("left",)
    assert ht.held_mouse_buttons == ()
    with pytest.raises(RuntimeError):
        with mouse_button_held("left"):
            raise RuntimeError("the drag broke")
    assert ht.held_mouse_buttons == ()  # released on the way out


def test_global_release_all_held_goes_through_the_tracker(clean_killswitch):
    pg = clean_killswitch
    killswitch.held_tracker.track_key_down("shift")
    assert release_all_held() == ["key:shift"]
    assert pg.called("up", "shift")


# ----------------------------------------------------------------------------------------------- listener
class RecordingPoller:
    instances: list["RecordingPoller"] = []

    def __init__(self, key, on_press, on_release, every):
        self.key, self.on_press, self.on_release, self.every = key, on_press, on_release, every
        self.started = self.stopped = False
        RecordingPoller.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def test_listener_starts_on_the_esc_poller_and_stops_cleanly(monkeypatch):
    RecordingPoller.instances = []
    monkeypatch.setattr(killswitch.sys, "platform", "win32")
    monkeypatch.setattr(killswitch, "KeyPoller", RecordingPoller)
    ks = KillSwitch()
    assert ks.start_global_listener(poll_every=0.02) is True
    assert ks.active is True and ks.listening is True and ks.problem == ""
    poller = RecordingPoller.instances[-1]
    assert (poller.key, poller.every, poller.started) == ("esc", 0.02, True)
    assert ks.start_global_listener() is True and len(RecordingPoller.instances) == 1  # already running: not twice
    poller.on_press()  # first Esc from the poller thread
    assert ks.aborted is False
    poller.on_press()  # second Esc right away
    assert ks.aborted is True
    ks.stop_global_listener()
    assert ks.active is False and poller.stopped is True


def test_a_listener_that_cannot_be_registered_is_reported_and_blocks_live(monkeypatch):
    class Boom:
        def __init__(self, *a, **k):
            raise RuntimeError("no desktop session")

    monkeypatch.setattr(killswitch.sys, "platform", "win32")
    monkeypatch.setattr(killswitch, "KeyPoller", Boom)
    ks = KillSwitch()
    assert ks.start_global_listener() is False
    assert ks.active is False
    assert "could not be registered" in ks.problem and "no desktop session" in ks.problem
    # the live mode asks the process-wide switch, so put the problem there for this check
    monkeypatch.setattr(killswitch.global_kill_switch, "problem", ks.problem)
    why = live_blocked_reason(SimpleNamespace(data={"safety": {"kill_switch": True}}))
    assert why.startswith("live/drive mode cannot start:") and "no desktop session" in why


@pytest.mark.parametrize("flag", [False, "false", "False", "0", "no", "off", "hayır", "hayir"])
def test_live_mode_refuses_to_start_when_the_kill_switch_is_off(flag):
    why = live_blocked_reason(SimpleNamespace(data={"safety": {"kill_switch": flag}}))
    assert "kill switch is disabled" in why and "live/drive mode cannot start" in why


def test_live_mode_is_allowed_when_the_switch_is_on_and_healthy():
    assert live_blocked_reason(SimpleNamespace(data={"safety": {"kill_switch": True}})) == ""
    assert live_blocked_reason(SimpleNamespace(data={})) == ""  # default on
    assert live_blocked_reason(SimpleNamespace(data=None)) == ""
    assert live_blocked_reason(SimpleNamespace()) == ""


# ----------------------------------------------------------------------------------------------- sleep / loops
def test_abortable_sleep_returns_at_once_when_already_aborted():
    calls: list[float] = []
    killswitch.global_kill_switch.trigger_abort("double Esc")
    assert abortable_sleep(5.0, calls.append) is True
    assert calls == []


def test_abortable_sleep_keeps_a_replaced_sleep_and_waits_once():
    calls: list[float] = []
    assert abortable_sleep(1.25, calls.append) is False
    assert calls == [1.25]
    assert abortable_sleep(0, calls.append) is False
    assert calls == [1.25]


def test_abortable_sleep_treats_a_patched_time_sleep_as_a_stub(monkeypatch):
    # tests replace time.sleep on the shared time module; a 13 ms request can return in 0 ms on Windows, so the wait
    # must not be judged by how long a slice took
    calls: list[float] = []
    monkeypatch.setattr(time, "sleep", calls.append)
    assert abortable_sleep(1.5, time.sleep) is False
    assert calls == [1.5]


def test_abortable_sleep_wakes_within_a_slice_when_the_switch_fires():
    ks = killswitch.global_kill_switch
    timer = threading.Timer(0.05, lambda: ks.trigger_abort("double Esc"))
    timer.start()
    t0 = time.monotonic()
    try:
        assert abortable_sleep(5.0, time.sleep, time.monotonic) is True
    finally:
        timer.cancel()
    assert time.monotonic() - t0 < 0.5


def test_abortable_sleep_finishes_normally_without_an_abort():
    t0 = time.monotonic()
    assert abortable_sleep(0.06, time.sleep, time.monotonic) is False
    assert time.monotonic() - t0 >= 0.055  # the whole wait really passed, not the first slice


class _Obs:
    """A page with one button; the click is where the user hits Esc twice."""

    kind = "fake"

    def __init__(self):
        self.acts: list[tuple] = []

    def observe(self):
        return Observation("home", "https://x/home", [Element(1, "a", "Ayarlar", False),
                                                      Element(2, "a", "Haberler", False)])

    def click(self, element_id):
        self.acts.append(("click", element_id))
        killswitch.global_kill_switch.trigger_abort("double Esc")  # the double Esc lands while the click runs

    def type(self, element_id, text, submit):
        self.acts.append(("type", element_id, text))

    def scroll(self, down):
        self.acts.append(("scroll", down))

    def back(self):
        self.acts.append(("back",))

    def press_enter(self):
        self.acts.append(("enter",))


class _Decider:
    names = ["fake"]

    def __init__(self, *picks):
        self.picks = list(picks)

    def decide(self, state, questions):
        label, conf, done = self.picks.pop(0)
        assert label in questions["next"].criteria
        return Decision({"next": Answer("choice", label, conf), "done": Answer("noul", done, 1.0)}, "fake", 0.01)


def test_reflex_loop_stops_right_after_the_abort_and_takes_no_more_actions():
    obs = _Obs()
    dec = _Decider(("click_1", 0.9, 0.0), ("click_2", 0.9, 0.0), ("done", 0.9, 0.95))
    res = ReflexLoop(obs, dec, settle=0).run("Ayarlar'ı aç")
    assert res.status == "aborted"
    assert "double Esc" in res.reason
    assert obs.acts == [("click", 1)]  # the second step was never taken
    assert any("KILL SWITCH" in line for line in res.log)


def test_screen_agent_does_not_even_look_at_the_screen_after_an_abort():
    from alice.reflex.agent import ScreenAgent

    class NeverObs:
        def screen(self, goal=""):
            raise AssertionError("the screen must not be read once the kill switch fired")

    killswitch.global_kill_switch.trigger_abort("double Esc")
    res = ScreenAgent(NeverObs(), None, settle=0).run("Kaydet'e bas")
    assert res.status == "aborted" and res.steps == 0
    assert "double Esc" in res.reason


def test_tool_context_cancelled_follows_the_kill_switch():
    from alice.tools.base import ToolContext

    ctx = ToolContext(cwd=Path("."), config=None)  # type: ignore[arg-type]
    assert ctx.cancelled() is False
    killswitch.global_kill_switch.trigger_abort("double Esc")
    assert ctx.cancelled() is True  # every tool token is cancelled, agent Stop button or not


def test_reflex_verdict_explains_the_kill_switch_abort():
    from alice.tools.meta import reflex_verdict

    verdict = reflex_verdict("aborted")
    assert "STOPPED" in verdict and "double Esc" in verdict
