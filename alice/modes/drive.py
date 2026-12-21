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

`drive_takeover_guard` in the computer-use feature flags (#1383) turns the monitor off; the opt-in and the speed stay.
"""

from __future__ import annotations

import math
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from alice.tools.base import ToolError

SECTION = "drive"
ARM_SECONDS = 15.0  # the monitor stays armed this long after ALICE's last input: a takeover between steps counts too
DEFAULT_TOLERANCE = 8.0  # px of pointer drift that is not a takeover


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


def _abort_all() -> None:
    from alice.safety.killswitch import global_kill_switch

    global_kill_switch.trigger_abort("the user took over the mouse or keyboard")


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

    def reset(self) -> None:
        """A new turn: an earlier takeover no longer stops ALICE."""
        with self._lock:
            self.taken_at, self.why = None, ""

    # ------------------------------------------------------------------ events
    def _ignored(self, injected: bool) -> bool:
        return injected or self.tag.active or not self.armed or self.taken

    def mouse(self, x: float, y: float, injected: bool = False) -> bool:
        """A pointer position. True when it was the user taking over."""
        if self._ignored(injected):
            if injected or self.tag.active:
                self.anchor = (float(x), float(y))  # ALICE's own move: the pointer is hers to leave there
            return False
        if self.anchor is None:
            self.anchor = (float(x), float(y))
            return False
        if math.hypot(x - self.anchor[0], y - self.anchor[1]) <= self.tolerance:
            return False  # drift, not a deliberate move
        return self._take("the mouse moved")

    def click(self, injected: bool = False) -> bool:
        return False if self._ignored(injected) else self._take("a mouse button was pressed")

    def key(self, name: str = "", injected: bool = False) -> bool:
        return False if self._ignored(injected) else self._take(f"a key was pressed{f' ({name})' if name else ''}")

    def _take(self, why: str) -> bool:
        with self._lock:
            if self.taken_at is not None:
                return False
            self.taken_at, self.why = self.clock(), why
            self._armed_until = 0.0
        try:
            self.on_takeover()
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

        def on_move(x: Any, y: Any, *rest: Any) -> None:
            self.mouse(float(x), float(y), injected(rest))

        def on_click(x: Any, y: Any, button: Any, pressed: Any, *rest: Any) -> None:
            if pressed:
                self.click(injected(rest))

        def on_press(key: Any, *rest: Any) -> None:
            self.key(str(getattr(key, "name", "") or getattr(key, "char", "") or ""), injected(rest))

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


def before_input(ctx: Any, mon: UserTakeoverMonitor | None = None) -> None:
    """Right before ALICE's own mouse / keyboard input in Drive mode: refuse when Drive is off in the settings or the
    user has taken over; otherwise watch the user from now on."""
    config = getattr(ctx, "config", None)
    if not drive_allowed(config):
        raise DriveNotAllowed("drive_not_allowed: ALICE may not use the mouse and keyboard ([drive] "
                              "allow_drive_mode = false). Show the step instead (guide) or ask the user to turn it on.")
    from alice import feature_flags

    if not feature_flags.enabled("drive_takeover_guard"):
        return
    m = mon or monitor
    if m.taken:
        raise UserTakeover(f"user_takeover: the user took over ({m.why}); stop and ask before using the mouse or "
                           "keyboard again")
    m.tolerance = tolerance(config)
    m.listen()
    m.arm(_pointer(m))


@contextmanager
def driving(ctx: Any, mon: UserTakeoverMonitor | None = None) -> Iterator[None]:
    """ALICE's own input in Drive mode: checked before, hers while it runs, the pointer re-anchored after. Guide mode
    and a dry run send nothing and pass through (their own gates refuse or record the input)."""
    from alice.modes.policy import current_mode

    if current_mode(ctx) != "drive":
        yield
        return
    m = mon or monitor
    before_input(ctx, m)
    try:
        with m.tag.ours():
            yield
    finally:
        m.arm(_pointer(m))


def new_turn(mon: UserTakeoverMonitor | None = None) -> None:
    """A new turn of the user's: a takeover in an earlier one no longer refuses input."""
    (mon or monitor).reset()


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
