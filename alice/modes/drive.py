"""Drive mode: ALICE's real mouse and keyboard, only when allowed, and never against the user (issue #1375).

When ALICE drives the real mouse and keyboard (`computer`, the reflex loop, `ui_act`'s fallback), the user must stay
in charge:

- `allow_drive_mode` (``[drive]`` in config.toml) turned off makes every Drive input refuse at once
  (`DriveNotAllowed`), before anything moves;
- `speed` picks how deliberately ALICE acts: the pause on the HUD's click preview and the gap between typed
  characters (`SPEED_PROFILES`);
- the `UserTakeoverMonitor` watches the physical mouse and keyboard while ALICE drives. A deliberate move (more than
  `takeover_tolerance` pixels from where ALICE left the pointer, so a head pointer's or a gamepad's drift does not
  count), a click or a key press by the user stops ALICE right away: the same abort as the double-Esc kill switch
  (#1378), which lifts every held key and button and stops the loops; the next input step refuses (`UserTakeover`).
  ALICE's own synthetic events never count: the OS marks them injected where it can (Windows, Xorg), and while
  ALICE's own input runs (`InjectedInputTag`) its events are hers.
- What a takeover does is `on_takeover` (#1538, ALICE Live): ``pause`` (the default) lifts every key and button
  ALICE holds and waits at her next input until the user has let go of the mouse and keyboard for `resume_after`
  seconds, then she goes on from there; ``stop`` stops her as above. A pause ends in a stop when the kill switch or
  Stop is pressed, or when the user keeps control for MAX_PAUSE seconds.
- The mouse and keyboard the user answers ALICE's own question with (Allow, Confirm, a choice) is not a takeover (#1581,
  `question`): while it is open she sends nothing, and what they allow is sent. Moving on after the answer, or working in
  another window while it is open, still takes control.
- What the user says while she works counts before her next input (#1582, `hear_out`): she sends nothing while they
  speak, and a wish for something else, or Stop, ends the job there. The key they talk with is no takeover, and what they
  press in one of ALICE's own windows only ever pauses her: they are talking to her.

`drive_takeover_guard` in the computer-use feature flags (#1383) turns the monitor off; the opt-in and the speed stay.
"""

from __future__ import annotations

import contextvars
import math
import re
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from alice.tools.base import ToolError

SECTION = "drive"
ARM_SECONDS = 15.0  # the monitor stays armed this long after ALICE's last input: a takeover between steps counts too
DEFAULT_TOLERANCE = 8.0  # px of pointer drift that is not a takeover
DEFAULT_RESUME_AFTER = 2.5  # s the user leaves the mouse and keyboard alone before ALICE goes on after a takeover
ANSWER_PRESS = 0.6  # s: a press this shortly before the answer is the answer, whatever window it landed in
MAX_PAUSE = 120.0  # s a takeover may last before ALICE gives the job back instead of waiting
ON_TAKEOVER = ("pause", "stop")
SWITCHES = frozenset({"alt", "alt_l", "cmd", "cmd_l", "cmd_r"})  # as pynput calls them; AltGr is a letter
BAR_GOES = 0.5  # s ALICE Live's bar gets to go when it lies over the place of a click
BAR_STAYS_AWAY = 0.15  # s until it is back: the click has to arrive at the window under it first


@dataclass(frozen=True)
class SpeedProfile:
    preview: float  # s the HUD's click preview shows before the click
    type_interval: float  # s between typed characters


SPEED_PROFILES = {
    "deliberate": SpeedProfile(0.8, 0.06),
    "balanced": SpeedProfile(0.4, 0.01),  # what ALICE did before the profiles
    "fast": SpeedProfile(0.0, 0.0),
}
DEFAULT_SPEED = "balanced"


class DriveNotAllowed(ToolError):
    kind = "drive_not_allowed"


class UserTakeover(ToolError):
    kind = "user_takeover"


class UserResumed(ToolError):
    """After a pausing takeover the user let go: the step ALICE was about to take was chosen on the screen as it was
    before, so it is not sent; she looks again and goes on (the reflex loop reads it as a stale target)."""

    kind = "user_resumed"


class JobEnded(ToolError):
    """The user ended the running screen job: nothing more is sent for it, and it is not tried another way."""

    kind = "mode_refusal"


class UserSpoke(JobEnded):
    """The user asked for something else while ALICE worked (#1582)."""


class JobStopped(JobEnded):
    """The user pressed or said Stop."""


def settings(config: Any) -> dict[str, Any]:
    data = getattr(config, "data", None)
    sec = data.get(SECTION) if isinstance(data, dict) else None
    return sec if isinstance(sec, dict) else {}


def drive_allowed(config: Any) -> bool:
    value = settings(config).get("allow_drive_mode", True)
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def speed(config: Any) -> SpeedProfile:
    return SPEED_PROFILES.get(str(settings(config).get("speed") or DEFAULT_SPEED).strip().lower(),
                              SPEED_PROFILES[DEFAULT_SPEED])


def tolerance(config: Any) -> float:
    try:
        value = float(settings(config).get("takeover_tolerance", DEFAULT_TOLERANCE))
    except (TypeError, ValueError):
        return DEFAULT_TOLERANCE
    return value if math.isfinite(value) and value >= 0 else DEFAULT_TOLERANCE


def on_takeover(config: Any) -> str:
    """What a takeover does: "pause" (wait for the user to let go, then go on) or "stop"."""
    value = str(settings(config).get("on_takeover") or "pause").strip().lower()
    return value if value in ON_TAKEOVER else "pause"


def resume_after(config: Any) -> float:
    try:
        value = float(settings(config).get("resume_after", DEFAULT_RESUME_AFTER))
    except (TypeError, ValueError):
        return DEFAULT_RESUME_AFTER
    return min(30.0, max(0.5, value)) if math.isfinite(value) else DEFAULT_RESUME_AFTER


class InjectedInputTag:
    """ALICE's own input in progress: events while it runs, and for `grace` seconds after (the OS delivers the last
    ones of a glide a moment later), are hers, not the user's."""

    def __init__(self, grace: float = 0.2, clock: Callable[[], float] = time.monotonic) -> None:
        self._depth = 0
        self._until = 0.0
        self.grace = grace
        self.clock = clock
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        with self._lock:
            return self._depth > 0 or self.clock() < self._until

    @property
    def sending(self) -> bool:
        with self._lock:
            return self._depth > 0

    @contextmanager
    def ours(self) -> Iterator[None]:
        with self._lock:
            self._depth += 1
        try:
            yield
        finally:
            with self._lock:
                self._depth -= 1
                self._until = self.clock() + self.grace


def _frame(tint: str | None, ttl: float = 6.0) -> None:
    """ALICE Live's light round the screen (#1538): blue while ALICE drives, green while the user has the mouse and
    keyboard, none once she stops. Only when the HUD runs; drawing never gets in the way of the input."""
    try:
        from alice.hud import client, views

        if not client.pointing():
            return
        if tint:
            from alice.tools import screens

            views.live_frame(tint, ttl, **({"on": there} if (there := screens.place()) else {}))
        else:
            views.live_frame_clear()
    except Exception:  # noqa: BLE001 - the frame is a picture: no HUD, no frame
        pass


def _abort_all() -> None:
    from alice.safety.killswitch import global_kill_switch

    global_kill_switch.trigger_abort("the user took over the mouse or keyboard")
    _frame(None)


def _let_go() -> None:
    """A pausing takeover: lift every key and button ALICE holds, so nothing stays pressed under the user's hand."""
    from alice.safety.killswitch import release_all_held

    try:
        release_all_held()
    except Exception:  # noqa: BLE001 - nothing held, or no input library: nothing to lift
        pass
    _frame("green", MAX_PAUSE + 5)  # the user's control, until ALICE goes on or gives the job back


def _window_at(at: tuple[float, float] | None = None) -> tuple[int, str] | None:
    """The window under `at` (None: the one with the keyboard) and its title. None: no answer, or a system that can't tell: outside
    Windows only X11 can, while ALICE has a hand of her own there."""
    if sys.platform != "win32":
        from alice.modes import own

        return own.window_at(at)
    try:
        import ctypes
        import ctypes.wintypes as wintypes

        u32 = ctypes.windll.user32
        if at is None:
            hwnd = u32.GetForegroundWindow()
        else:
            u32.WindowFromPoint.argtypes, u32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
            hwnd = u32.WindowFromPoint(wintypes.POINT(int(at[0]), int(at[1])))
        root = u32.GetAncestor(wintypes.HWND(hwnd), 2)  # 2: GA_ROOT
        if not root:
            return None
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(wintypes.HWND(root), buf, 256)
        return int(root), buf.value
    except Exception:  # noqa: BLE001 - no answer is not evidence
        return None


def _alices_window(at: tuple[float, float] | None = None) -> bool | None:
    """Is the window under `at` (None: the one with the keyboard) one of ALICE's? None: this system can't tell. By
    title, as the bar, the chat and a browser showing either are processes of their own."""
    found = _window_at(at)
    return None if found is None else re.search(r"\bALICE\b", found[1]) is not None


def _show_window(hwnd: int, on: bool) -> None:
    import ctypes
    from ctypes import wintypes

    # 8: SW_SHOWNA, back without the keyboard; 0: SW_HIDE. Async: a bar that hangs must not hold the click up.
    ctypes.windll.user32.ShowWindowAsync(wintypes.HWND(hwnd), 8 if on else 0)  # type: ignore[attr-defined]


def bar_is_open() -> bool:
    """Windows: is there a window of ALICE Live's? It may be hidden."""
    if sys.platform != "win32":
        return False
    import ctypes

    from alice.reflex.observers import BAR_TITLE

    return bool(ctypes.windll.user32.FindWindowW(None, BAR_TITLE))


@contextmanager
def clear_of_bar(*points: tuple[float, float] | None) -> Iterator[None]:
    """Round a click or a drag at real screen positions: when ALICE Live's bar or card lies over one of them, it is hidden
    until the input has arrived. ALICE's pictures leave the bar out, so she can't see that it is in the way, and the click
    landed on the bar. If it doesn't go away nothing is sent. Only Windows tells what is under a point."""
    from alice.reflex.observers import BAR_TITLE

    def bar() -> int:
        found = (_window_at(p) for p in points if p is not None)
        return next((w[0] for w in found if w is not None and w[1].strip() == BAR_TITLE), 0)

    hwnd = bar()
    if not hwnd:
        yield
        return
    if sys.platform != "win32":  # X11, with ALICE's own mouse: the bar is not taken away there
        raise ToolError("ALICE's own bar lies over that place, so nothing was sent there. Scroll so that the target is elsewhere, or ask "
                        "the user to drag the bar away.")
    try:
        _show_window(hwnd, False)
        end = time.monotonic() + BAR_GOES
        while bar():
            if time.monotonic() >= end:
                raise ToolError("ALICE's own bar lies over that place and did not go away, so nothing was sent there. Scroll "
                                "so that the target is elsewhere, or ask the user to drag the bar away.")
            time.sleep(0.01)
        yield
        time.sleep(BAR_STAYS_AWAY)
    finally:
        _show_window(hwnd, True)


class Question:
    """One of ALICE's own questions while it is open (UserTakeoverMonitor.asking)."""

    def __init__(self, step: bool, watched: bool):
        self.step = step  # it asks whether a step that is already chosen may go out
        self.watched = watched  # the user's hand was being watched when it came up
        self.allowed = False  # set by the asker: the user said yes to the step it showed
        self.presses: list[tuple[float, bool | None]] = []  # when, and whether in a window of ALICE's

    def worked_elsewhere(self, now: float) -> bool:
        """Did the user click or type in another window while it was open?"""
        return any(ours is False and not (n == len(self.presses) and now - at <= ANSWER_PRESS)
                   for n, (at, ours) in enumerate(self.presses, 1))


class UserTakeoverMonitor:
    """Physical mouse and keyboard events while ALICE drives. mouse() / key() take the events (from the OS listener or
    a test); on_takeover runs once, in the thread of the event that took over."""

    def __init__(self, tolerance_px: float = DEFAULT_TOLERANCE, on_takeover: Callable[[], None] | None = None,
                 tag: InjectedInputTag | None = None, clock: Callable[[], float] = time.monotonic,
                 arm_seconds: float = ARM_SECONDS):
        self.tolerance = float(tolerance_px)
        self.on_takeover = on_takeover or _abort_all
        self.tag = tag or InjectedInputTag()
        self.clock = clock
        self.arm_seconds = arm_seconds
        self.anchor: tuple[float, float] | None = None  # where ALICE left the pointer
        self.taken_at: float | None = None
        self.why = ""
        self.pausing = False  # a takeover pauses ALICE (on_takeover = "pause") instead of stopping her
        self.last_user_at = 0.0  # the user's last own event while they have control
        self.moved_only = False  # the takeover was a mouse move, with no click or key since
        self.to_alice = False  # it was a press in one of ALICE's own windows: a pause, whatever on_takeover says
        self.talk_keys: frozenset[str] = frozenset()  # held to speak to her, in any app
        self.own_window: Callable[[tuple[float, float] | None], bool | None] = _alices_window
        self.driver = 0  # whose input it was last (`_job`)
        self.within: Callable[[], tuple[int, ...]] | None = None  # ALICE's own hand: the windows she works in; the user's hand counts there only
        self.clicked_at, self.switching_at = -1e9, -1e9  # the user's last click, and Alt or Win: which window comes to the front is their doing
        self.clicked: tuple[float, float] | None = None  # (alice/tools/screens.py)
        self._questions: tuple[Question, ...] = ()
        self._armed_until = 0.0
        self._lock = threading.Lock()
        self._listeners: list[Any] = []

    # ------------------------------------------------------------------ state
    @property
    def armed(self) -> bool:
        return self.clock() < self._armed_until

    @property
    def taken(self) -> bool:
        return self.taken_at is not None

    def arm(self, pointer: tuple[float, float] | None = None) -> None:
        """ALICE drives now (or again): watch for the next arm_seconds; pointer is where the pointer is."""
        with self._lock:
            self._armed_until = self.clock() + self.arm_seconds
            if pointer is not None:
                self.anchor = (float(pointer[0]), float(pointer[1]))

    def disarm(self) -> None:
        with self._lock:
            self._armed_until = 0.0

    @property
    def paused(self) -> bool:
        """The user has control and ALICE waits for them to let go."""
        return self.taken and (self.pausing or self.to_alice)

    def idle_for(self) -> float:
        """Seconds since the user's last own event while they have control."""
        return max(0.0, self.clock() - self.last_user_at)

    def reset(self) -> None:
        """A new turn: an earlier takeover no longer stops ALICE."""
        with self._lock:
            self.taken_at, self.why = None, ""

    def resume(self, pointer: tuple[float, float] | None = None) -> None:
        """The user let go: ALICE drives again from where the pointer is now."""
        with self._lock:
            self.taken_at, self.why = None, ""
            if pointer is not None:
                self.anchor = (float(pointer[0]), float(pointer[1]))

    # ------------------------------------------------------------------ ALICE's own questions (#1581)
    @contextmanager
    def asking(self, step: bool = True) -> Iterator[Question]:
        """A question of ALICE's is open: the user reaches for the mouse or the keyboard to answer her."""
        q = Question(step, self.armed or self.taken)
        with self._lock:
            self._questions += (q,)
        try:
            yield q
        finally:
            with self._lock:
                self._questions = tuple(o for o in self._questions if o is not q)
            self._answered(q)

    def _answered(self, q: Question) -> None:
        if q.watched and q.worked_elsewhere(self.clock()):
            # The screen the step was chosen on may be gone. A choice decides what comes next: it never ends the job.
            if not self.taken and (q.step or self.pausing):
                self._take("the user worked in another window while ALICE asked")
        elif q.allowed and self.paused and self.moved_only:
            self.resume(self.anchor)  # only the pointer had moved, and "Allow" says go on

    def _pressed(self, at: tuple[float, float] | None, injected: bool) -> bool:
        """A click or a key while a question is open: noted there, judged when it is answered."""
        if not self._questions or injected or self.tag.active:
            return False
        row = (self.clock(), self.own_window(at))
        for q in self._questions:
            q.presses.append(row)
        return True

    # ------------------------------------------------------------------ events
    # `sure`: the system marks ALICE's own events, so one without the mark is the user's, also while she is sending. Without it a
    # user who reached for the mouse was not noticed before a long drag or a key held for seconds was over.
    def _hers(self, injected: bool, sure: bool = False) -> bool:
        return injected or (self.tag.active and not sure)

    def _ignored(self, injected: bool, sure: bool = False) -> bool:
        hers = self._hers(injected, sure)
        if self.taken and not hers:
            self.last_user_at = self.clock()  # still the user's hand: a pause waits until it rests
        return hers or not (self.armed or self.tag.sending) or self.taken

    def mouse(self, x: float, y: float, injected: bool = False, sure: bool = False) -> bool:
        """A pointer position. True when it was the user taking over."""
        if self._ignored(injected, sure) or self._questions:
            if self._hers(injected, sure) or self._questions:
                self.anchor = (float(x), float(y))  # ALICE's own move, or the user's way to her question
            return False
        if self.anchor is None or self.within is not None:
            self.anchor = (float(x), float(y))  # with a pointer of her own, the user's goes where it likes
            return False
        if math.hypot(x - self.anchor[0], y - self.anchor[1]) <= self.tolerance:
            return False  # drift, not a deliberate move
        return self._take("the mouse moved", moved=True)

    def click(self, injected: bool = False, at: tuple[float, float] | None = None, sure: bool = False) -> bool:
        if at is not None and not self._hers(injected, sure):
            self.clicked_at, self.clicked = self.clock(), at
        if self._pressed(at or self.anchor, injected):
            return False
        return self._press("a mouse button was pressed", injected, at or self.anchor, sure)

    def key(self, name: str = "", injected: bool = False, sure: bool = False) -> bool:
        if name in SWITCHES and not self._hers(injected, sure):
            self.switching_at = self.clock()
        if name and name in self.talk_keys:
            return False
        if self._pressed(None, injected):
            return False
        return self._press(f"a key was pressed{f' ({name})' if name else ''}", injected, sure=sure)

    def _press(self, why: str, injected: bool, at: tuple[float, float] | None = None, sure: bool = False) -> bool:
        if self.within is not None and not self.taken and not self._in_her_window(at):
            return False
        if self._ignored(injected, sure):
            if self.taken and not self._hers(injected, sure):
                self.moved_only = False
            return False
        return self._take(why, to_alice=self.own_window(at) is True)

    def _in_her_window(self, at: tuple[float, float] | None) -> bool:
        windows, found = self.within() if self.within is not None else (), _window_at(at)
        return found is not None and found[0] in windows

    def _take(self, why: str, moved: bool = False, to_alice: bool = False) -> bool:
        with self._lock:
            if self.taken_at is not None:
                return False
            self.taken_at, self.why, self.moved_only, self.to_alice = self.clock(), why, moved, to_alice
            self.last_user_at = self.taken_at
            self._armed_until = 0.0
        try:
            (_let_go if to_alice else self.on_takeover)()
        except Exception:  # noqa: BLE001 - the takeover is recorded; the next step refuses either way
            pass
        return True

    # ------------------------------------------------------------------ the OS listener
    def listen(self) -> bool:
        """Start the global mouse and keyboard listeners (pynput). False when they can't run here."""
        if self._listeners:
            return True
        try:
            from pynput import keyboard, mouse
        except Exception:  # noqa: BLE001 - no pynput (the voice extra) or no display: Drive runs without the guard
            return False

        def injected(args: tuple[Any, ...]) -> bool:
            # pynput >= 1.8 passes the OS's "injected" flag as the last argument where the platform has one.
            return bool(args) and type(args[-1]) is bool and args[-1]

        def sure(args: tuple[Any, ...]) -> bool:
            return sys.platform == "win32" and bool(args) and type(args[-1]) is bool

        def on_move(x: Any, y: Any, *rest: Any) -> None:
            self.mouse(float(x), float(y), injected(rest), sure(rest))

        def on_click(x: Any, y: Any, button: Any, pressed: Any, *rest: Any) -> None:
            if pressed:
                self.click(injected(rest), (float(x), float(y)), sure(rest))

        def on_press(key: Any, *rest: Any) -> None:
            self.key(str(getattr(key, "name", "") or getattr(key, "char", "") or ""), injected(rest), sure(rest))

        try:
            ms = mouse.Listener(on_move=on_move, on_click=on_click)
            kb = keyboard.Listener(on_press=on_press)
            for lst in (ms, kb):
                lst.daemon = True
                lst.start()
        except Exception:  # noqa: BLE001
            return False
        self._listeners = [ms, kb]
        return True


monitor = UserTakeoverMonitor()


def question(step: bool = True) -> Any:
    """`with question() as q:` round every question of ALICE's to the user; set `q.allowed` when they said yes."""
    return monitor.asking(step)


def listening(mon: UserTakeoverMonitor | None = None) -> None:
    """The user has started to talk to ALICE: reaching for the key, the bar or its microphone was not taking control."""
    m = mon or monitor
    if m.taken and (m.moved_only or m.to_alice):
        m.resume(m.anchor)


def hear_out(ctx: Any, sending: bool = False) -> None:
    """The user comes first (#1582): wait while they speak, and end the job here when they stopped it or asked for
    something else. Called between the steps of a screen job, and with `sending` right before an input: one that had to
    wait is chosen again, as the screen and the focus may have moved on meanwhile."""
    from alice.modes.interject import Interjection
    from alice.safety.killswitch import global_kill_switch

    state = getattr(ctx, "state", None)
    agent = state.get("agent") if isinstance(state, dict) else None
    cancel = getattr(agent, "cancel", None)
    said = getattr(agent, "interjection", None)
    said = said if isinstance(said, Interjection) else None

    def stopped() -> bool:
        return (isinstance(cancel, threading.Event) and cancel.is_set()) or (said is not None and said.halted)

    waited = False
    while said is not None and said.speaking and not stopped() and not global_kill_switch.aborted:
        waited = True
        time.sleep(0.02)
    if global_kill_switch.aborted:
        # Esc twice while a model was choosing the step: its answer came after the abort, and was still clicked.
        raise JobStopped("mode_refusal: the user stopped ALICE (Esc twice); nothing more was sent for this")
    if stopped():
        raise JobStopped("mode_refusal: the user stopped ALICE; nothing more was sent for this")
    if said is not None and said.redirected():
        raise UserSpoke("mode_refusal: the user said something else while this ran, so it ends here. What was done stays "
                        "done; their message comes next")
    if waited and sending:
        raise UserResumed("user_resumed: the user was speaking, so this step was not sent. Look at the screen again, then "
                          "go on.")


def _talk_keys(config: Any) -> frozenset[str]:
    """The keys held to speak to ALICE, by the listener's names ("f9", "scroll_lock")."""
    data = getattr(config, "data", None) or {}
    names = [(data.get(sec, {}) or {}).get(key) for sec, key in (("live", "talk_key"), ("voice", "ptt_key"))]
    return frozenset(str(n).strip().strip("<>").lower() for n in names if n)


def _pointer(m: UserTakeoverMonitor | None = None) -> tuple[float, float] | None:
    """Where the pointer is, read through the listener's own library; None without a listener (nothing to compare)."""
    if not (m or monitor)._listeners:
        return None
    try:
        from pynput import mouse

        x, y = mouse.Controller().position
        return (float(x), float(y))
    except Exception:  # noqa: BLE001
        return None


def _taken(m: UserTakeoverMonitor) -> UserTakeover:
    return UserTakeover(f"user_takeover: the user took over ({m.why}); stop and ask before using the mouse or keyboard again")


def _nowhere() -> tuple[int, ...]:
    """The windows in which the user's own click or key takes over from a hand of ALICE's own: none. It was the one she worked in, and
    whoever clicked beside her in the same browser window stopped her. Esc twice, "dur" and Stop end her job."""
    return ()


def before_input(ctx: Any, mon: UserTakeoverMonitor | None = None, own: Any = None) -> None:
    """Right before ALICE's own mouse / keyboard input in Drive mode: refuse when Drive is off in the settings or the
    user has taken over; otherwise watch the user from now on. own: the hand of ALICE's own she sends with
    (alice/modes/own/). The user goes on with their mouse and keyboard then, in any window, and nothing of that takes over."""
    from alice.modes.policy import current_mode

    config = getattr(ctx, "config", None)
    if not drive_allowed(config) and current_mode(ctx) != "background":
        raise DriveNotAllowed("drive_not_allowed: ALICE may not use the mouse and keyboard ([drive] "
                              "allow_drive_mode = false). Show the step instead (guide) or ask the user to turn it on.")
    from alice.safety.killswitch import global_kill_switch, live_blocked_reason

    if blocked := live_blocked_reason(config):  # no emergency stop, no Drive: what Settings says about the switch
        raise DriveNotAllowed(f"drive_not_allowed: {blocked}. Tell the user; nothing was sent.")
    m = mon or monitor
    if m.taken and not m.paused and global_kill_switch.aborted:  # the takeover itself set the abort: say which it was
        raise _taken(m)
    state = getattr(ctx, "state", None)
    if isinstance(state, dict) and state.get("going_on") is not None:
        from alice.tools import going_on

        going_on.let_it_end(ctx)
    hear_out(ctx, sending=True)
    talk_over = state.get("talk_over") if isinstance(state, dict) else None
    if talk_over is not None:  # one live model hears the user while ALICE works (#1590): wait, or give this step up
        talk_over()
    from alice import feature_flags

    if not feature_flags.enabled("drive_takeover_guard"):
        return
    m.driver = _job(ctx)
    m.within = _nowhere if own is not None else None
    m.pausing = on_takeover(config) == "pause"
    m.on_takeover = _let_go if m.pausing else _abort_all
    m.talk_keys = _talk_keys(config)
    if m.taken:
        if not m.paused:
            raise _taken(m)
        wait_for_user(ctx, m, resume_after(config))
        m.tolerance = tolerance(config)
        m.listen()
        m.arm(_pointer(m))
        raise UserResumed("user_resumed: the user had the mouse and keyboard and has let go; the screen may have "
                          "changed, so this step was not sent. Look at the screen again, then go on.")
    m.tolerance = tolerance(config)
    m.listen()
    m.arm(_pointer(m))


def wait_for_user(ctx: Any, m: UserTakeoverMonitor, after: float, max_pause: float = MAX_PAUSE,
                  sleep: Callable[[float], None] = time.sleep) -> None:
    """A pausing takeover: wait until the user has left the mouse and keyboard alone for `after` seconds, then let
    ALICE go on. The kill switch, Stop, or the user keeping control for `max_pause` seconds end it in a stop."""
    from alice.safety.killswitch import global_kill_switch

    state = getattr(ctx, "state", None)
    agent = state.get("agent") if isinstance(state, dict) else None
    cancel = getattr(agent, "cancel", None)
    started = m.clock()
    while m.taken:
        if global_kill_switch.aborted or (cancel is not None and cancel.is_set()):
            _frame(None)
            raise UserTakeover("user_takeover: the user took over and then stopped ALICE; do not go on")
        hear_out(ctx)  # they may have taken the mouse to show her what they mean
        if m.idle_for() >= after:
            m.resume(_pointer(m))
            _frame("blue")
            return
        if m.clock() - started >= max_pause:
            _frame(None)
            raise UserTakeover(f"user_takeover: the user kept control for {int(max_pause)} s ({m.why}); stop and ask "
                               "before using the mouse or keyboard again")
        sleep(0.1)


# The job whose step is being sent in this thread, so that a layer below it does not count as a second step.
_sending: contextvars.ContextVar[int] = contextvars.ContextVar("alice_drive_sending", default=0)


@contextmanager
def driving(ctx: Any, mon: UserTakeoverMonitor | None = None) -> Iterator[None]:
    """ALICE's own input in Drive mode: checked before, hers while it runs, the pointer re-anchored after. Guide mode
    and a dry run send nothing and pass through (their own gates refuse or record the input)."""
    from alice.modes.policy import current_mode

    from alice.modes import own

    if _sending.get() == _job(ctx):
        yield  # inside a step that was checked already (an observer's step that goes through ui_act)
        return
    hand = own.hand_for(ctx)
    if hand is not None:
        with _own_driving(ctx, mon or monitor, hand):
            yield
        return
    if current_mode(ctx) != "drive":
        yield
        return
    m = mon or monitor
    before_input(ctx, m)
    _frame("blue")  # ALICE has the mouse and keyboard: the screen says so (ALICE Live, #1538)
    token = _sending.set(_job(ctx))
    try:
        with m.tag.ours():
            yield
    finally:
        _sending.reset(token)
        m.arm(_pointer(m))


@contextmanager
def _own_driving(ctx: Any, m: UserTakeoverMonitor, hand: Any) -> Iterator[None]:
    """`driving` with a mouse and a keyboard of ALICE's own (#1747): the same checks before each input, and the user's stay
    theirs. In Drive mode, what can't be done that way borrows them for this one input, checked as ever; Background mode refuses it."""
    from alice.modes import own
    from alice.modes.policy import current_mode

    drives = current_mode(ctx) == "drive"
    before_input(ctx, m, hand)
    if drives:
        _frame("blue")

    @contextmanager
    def borrow() -> Iterator[None]:
        before_input(ctx, m, hand)  # a moment of the user's mouse is no job on it: what they do with it meanwhile stops nothing either
        from alice.tools.computer import unpark_mouse

        x, y = hand.at or (0, 0)
        unpark_mouse(int(x), int(y))  # resting in a corner all along it was no emergency stop
        try:
            yield
        finally:
            m.arm(_pointer(m))
            m.within = _nowhere

    token = _sending.set(_job(ctx))
    try:
        with m.tag.ours(), own.using(hand, borrow if drives else None):
            yield
    finally:
        _sending.reset(token)
        m.arm(_pointer(m))


def new_turn(mon: UserTakeoverMonitor | None = None) -> None:
    """A new turn of the user's: a takeover in an earlier one no longer refuses input."""
    (mon or monitor).reset()


def _job(ctx: Any) -> int:
    """Whose input it is: the conversation's state, one per chat."""
    return id(getattr(ctx, "state", None))


def turn_over(ctx: Any, mon: UserTakeoverMonitor | None = None) -> None:
    """A turn has ended (#1623): the user's next move takes nothing from ALICE, so there is nothing to watch for and no
    frame to show. Another job that uses the mouse keeps its watch: another chat's, or a screen task in the background."""
    from alice.computer_agent import screen_task_running

    if isinstance(getattr(ctx, "state", None), dict) and ctx.state.get("going_on") is not None:
        from alice.tools import going_on

        going_on.stop(ctx)
    if not screen_task_running():
        from alice.modes import own

        own.turn_over(ctx)
    m = mon or monitor
    if m.driver in (0, _job(ctx)) and not screen_task_running():
        from alice.tools import screens

        screens.SCREENS.over()
    if m.driver != _job(ctx) or m.tag.sending or screen_task_running():
        return
    m.driver = 0
    m.disarm()
    _frame(None)


class DriveExecutor:
    """Runs Drive steps one after another and stops at the user's takeover: a step after it does not run."""

    def __init__(self, ctx: Any, mon: UserTakeoverMonitor | None = None):
        self.ctx = ctx
        self.monitor = mon or monitor
        self.done = 0

    def step(self, fn: Callable[[], Any]) -> Any:
        with driving(self.ctx, self.monitor):
            out = fn()
        self.done += 1
        return out
