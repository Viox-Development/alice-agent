"""Global double-Esc kill switch and held-input tracker (issue #1378).

A fast computer-use loop (reflex, computer_task, live/drive) can go off-track while it is holding Shift/Ctrl/Alt or a
mouse button down. The kill switch is the way out that does not depend on the model, the chat or the UI thread being
free: Esc twice within `double_tap_window` (1.0 s) sets the abort flag that every action loop checks, releases every
key and mouse button the executors pressed down and did not release yet (HeldInputTracker), and runs the registered
abort callbacks (every chat's Stop, the voice agent) in the listener thread itself.

Windows listener: GetAsyncKeyState polling (alice.hotkeys.KeyPoller), the same way the push-to-talk key is read, not
pynput's WH_KEYBOARD_LL hook: Windows drops the whole hook chain when a low-level hook callback is slow, and the kill
switch must keep working exactly when everything else is stuck. Other systems use pynput's listener.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from alice.hotkeys import KeyPoller

log = logging.getLogger("alice.safety.killswitch")
# The real sleep, kept from import time: `sleep is not time.sleep` cannot tell a real sleep from a test stub, because
# tests patch time.sleep on the shared time module itself (_REAL_SLEEP stays the untouched builtin).
_REAL_SLEEP = time.sleep


def _pyautogui() -> Any:
    """pyautogui, imported only when an abort really has to send a key-up/mouse-up. A module function so tests can
    replace it: the real one lifts real keys on the user's desktop."""
    import pyautogui

    return pyautogui


class HeldInputTracker:
    """Keys and mouse buttons the executors pressed down and have not released yet (#1378).

    Every executor (hold_keys, game scan-code keys, drags, the browser extension's keyboard/mouse) registers what it
    holds down and unregisters it when it releases. An abort calls release_all(): whatever is still in the list goes
    up, in reverse order, through the same pyautogui the executors use (or through a release callback registered for
    inputs pyautogui cannot lift, e.g. a scan code sent with SendInput)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held_keys: list[str] = []
        self._held_mouse_buttons: list[str] = []
        self._custom_release_callbacks: list[Callable[[], None]] = []

    # ------------------------------------------------------------------ tracking
    @property
    def held_keys(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._held_keys)

    @property
    def held_mouse_buttons(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._held_mouse_buttons)

    def track_key_down(self, key: str) -> None:
        name = str(key)
        with self._lock:
            if name not in self._held_keys:
                self._held_keys.append(name)

    def track_key_up(self, key: str) -> None:
        name = str(key)
        with self._lock:
            if name in self._held_keys:
                self._held_keys.remove(name)

    def track_mouse_down(self, button: str = "left") -> None:
        name = str(button)
        with self._lock:
            if name not in self._held_mouse_buttons:
                self._held_mouse_buttons.append(name)

    def track_mouse_up(self, button: str = "left") -> None:
        name = str(button)
        with self._lock:
            if name in self._held_mouse_buttons:
                self._held_mouse_buttons.remove(name)

    def register_callback(self, callback: Callable[[], None]) -> None:
        """A release action of its own for something pyautogui cannot lift (called on abort, then forgotten)."""
        with self._lock:
            if callback not in self._custom_release_callbacks:
                self._custom_release_callbacks.append(callback)

    def unregister_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._custom_release_callbacks:
                self._custom_release_callbacks.remove(callback)

    # ------------------------------------------------------------------ abort
    def release_all(self, pyautogui_module: Any = None) -> list[str]:
        """Release every tracked key and mouse button, in reverse press order, and run the custom release callbacks.
        Returns what was released ("key:shift", "mouse:left", "callback"). A failing release does not stop the others:
        the tracker is emptied first, so nothing stays in it to be released again at some random later moment."""
        with self._lock:
            keys = list(reversed(self._held_keys))
            buttons = list(reversed(self._held_mouse_buttons))
            callbacks = list(self._custom_release_callbacks)
            self._held_keys.clear()
            self._held_mouse_buttons.clear()
            self._custom_release_callbacks.clear()
        released: list[str] = []
        pg = pyautogui_module
        if (keys or buttons) and pg is None:
            try:
                pg = _pyautogui()
            except Exception as e:  # noqa: BLE001 - no pyautogui here (headless test, missing package)
                log.warning("could not release held inputs %s: %s", ", ".join(keys + buttons), e)
                keys, buttons = [], []
        for k in keys:
            try:
                pg.keyUp(k)
                released.append(f"key:{k}")
            except Exception:  # noqa: BLE001 - one stuck key must not keep the rest down
                log.exception("could not release key %s", k)
        for b in buttons:
            try:
                lift(pg, b)
                released.append(f"mouse:{b}")
            except Exception:  # noqa: BLE001
                log.exception("could not release mouse button %s", b)
        for cb in callbacks:
            try:
                cb()
                released.append("callback")
            except Exception:  # noqa: BLE001
                log.exception("held-input release callback failed")
        return released


held_tracker = HeldInputTracker()


def release_all_held(pyautogui_module: Any = None) -> list[str]:
    """Release every key and mouse button held by an executor right now (100% of them; #1378)."""
    return held_tracker.release_all(pyautogui_module)


def lift(pg: Any, button: str, **how: Any) -> None:
    """The button up, wherever the pointer is: in a corner of the screen pyautogui raises its emergency stop before it does
    anything, also before it lets a button go, and the user was left with one that is held down."""
    from alice.tools import mouse

    safe = getattr(pg, "FAILSAFE", None)
    if safe:
        pg.FAILSAFE = False
    try:
        mouse.up(pg, button, **how)
    finally:
        if safe:
            pg.FAILSAFE = safe


@contextmanager
def mouse_button_held(button: str = "left") -> Iterator[None]:
    """A drag: the mouse button is down while the block runs, and known to be down if an abort comes in between."""
    held_tracker.track_mouse_down(button)
    try:
        yield
    finally:
        held_tracker.track_mouse_up(button)


class KillSwitch:
    """Esc twice within `double_tap_window` seconds (default 1.0 s) = emergency abort.

    notify_esc() is the input (the global listener, or a test); the second Esc runs the abort in the calling thread:
    the abort flag is set first (the loops check it themselves), then every held key/mouse button goes up, then the
    registered abort callbacks run. A single Esc does nothing; an Esc more than the window after the previous one
    only counts as the first of a new pair. The flag stays set until reset() at the start of the next turn, so a loop
    that looks a moment later still sees the abort."""

    def __init__(self, on_abort: Callable[[], None] | None = None, double_tap_window: float = 1.0):
        self.double_tap_window = float(double_tap_window)
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = [on_abort] if on_abort is not None else []
        self._last_esc: float | None = None  # monotonic time of a single Esc still waiting for its partner
        self._own_esc = 0  # Escapes ALICE is pressing right now
        self._own_until = 0.0  # and until when the last one can still be seen by the poller
        self._abort = threading.Event()
        self.by_esc = False
        self._listener: Any = None
        self._active = False
        self.problem = ""  # why the global listener is not running; live/drive mode refuses to start when set

    # ------------------------------------------------------------------ state
    @property
    def aborted(self) -> bool:
        """True from the moment the kill switch fired until reset() (the next turn)."""
        return self._abort.is_set()

    @property
    def active(self) -> bool:
        """Is the global Esc listener running?"""
        return self._active

    @property
    def listening(self) -> bool:
        return self._active

    def reset(self) -> None:
        """A new turn: forget the abort and any half-pressed Esc pair."""
        self._abort.clear()
        with self._lock:
            self._last_esc = None

    def register_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

    def unregister_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    # ------------------------------------------------------------------ trigger
    def notify_esc(self, t: float | None = None) -> bool:
        """An Esc key-down. True when this was the second Esc inside the window: the abort has just run.
        t: monotonic seconds (tests pass their own clock; None = time.monotonic())."""
        now = time.monotonic() if t is None else float(t)
        with self._lock:
            if self._own_esc or 0 < self._own_until - now <= self.OWN_TAIL:
                return False  # her own key: GetAsyncKeyState can't tell it from the user's
            last = self._last_esc
            fire = last is not None and 0.0 <= now - last <= self.double_tap_window
            self._last_esc = None if fire else now
        if fire:
            self.trigger_abort("double Esc")
            return True
        return False

    OWN_TAIL = 0.05  # s after her own Esc that still see it: the poller looks every 10 ms

    @contextmanager
    def own_esc(self, keys: Any) -> Iterator[None]:
        """Round ALICE's own key presses: two Escapes of hers within a second (closing two dialogs) stopped her own job
        as if the user had pressed them."""
        if not {"esc", "escape"} & {str(k).lower() for k in keys}:
            yield
            return
        with self._lock:
            self._own_esc += 1
        try:
            yield
        finally:
            with self._lock:
                self._own_esc -= 1
                self._own_until = time.monotonic() + self.OWN_TAIL

    def trigger_abort(self, reason: str = "") -> None:
        """Abort right now in this thread: set the flag, release the held inputs, run the abort callbacks."""
        with self._lock:
            self._abort.set()
            self.by_esc = reason == "double Esc"  # the user's own stop, not the mouse taken over or a corner
            callbacks = list(self._callbacks)
            self._last_esc = None
        if reason:
            log.warning("KILL SWITCH: %s", reason)
        released = release_all_held()
        if released:
            log.info("released held inputs: %s", ", ".join(released))
        for cb in callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001 - a broken callback must not keep the other ones (or a key) from running
                log.exception("kill switch abort callback failed")

    # ------------------------------------------------------------------ global listener
    def start_global_listener(self, poll_every: float = 0.01) -> bool:
        """Listen for the double Esc everywhere, no window focus needed. False (and self.problem says why) when the
        listener could not be registered: live/drive mode must not start then."""
        if self._active:
            return True
        self.problem = ""
        try:
            if sys.platform == "win32":
                # GetAsyncKeyState polling: no hook Windows can drop, and the poller thread calls notify_esc itself,
                # so a busy model or UI thread cannot delay the abort.
                listener: Any = KeyPoller("esc", on_press=self.notify_esc, on_release=lambda: None, every=poll_every)
                listener.start()
            else:
                from pynput import keyboard

                def on_press(key: Any) -> None:
                    if key == keyboard.Key.esc:
                        self.notify_esc()

                listener = keyboard.Listener(on_press=on_press)
                listener.daemon = True
                listener.start()
        except Exception as e:  # noqa: BLE001 - no pynput / no desktop session: reported through problem
            self.problem = f"the kill-switch Esc listener could not be registered: {e}"
            log.error(self.problem)
            self._listener = None
            self._active = False
            return False
        self._listener = listener
        self._active = True
        log.info("kill switch listening: Esc twice within %.1f s", self.double_tap_window)
        return True

    def stop_global_listener(self) -> None:
        listener, self._listener = self._listener, None
        self._active = False
        if listener is not None:
            try:
                listener.stop()
            except Exception:  # noqa: BLE001 - closing down
                pass


def abortable_sleep(seconds: float, sleep: Callable[[float], None], clock: Callable[[], float] | None = None,
                    slice: float = 0.02, stopped: Callable[[], bool] = lambda: False) -> bool:
    """Sleep up to `seconds`, waking as soon as the kill switch aborts (#1378). True = cut short by an abort.

    `sleep` and `clock` are passed in so every caller keeps its own module's `time`. The real sleep goes in short
    slices so an abort wakes it within one slice; a replaced sleep (a test stub) is called once with the whole wait so
    the test sees its exact calls. Nothing is judged by how long a slice took: on Windows time.sleep can return from a
    tick early (0-16 ms for a 13 ms request), which would end a real wait long before its time."""
    clock = clock or time.monotonic
    if global_kill_switch.aborted:
        return True
    if seconds <= 0:
        return False
    if sleep is not _REAL_SLEEP:
        sleep(seconds)
        return global_kill_switch.aborted
    end = clock() + seconds
    while not global_kill_switch.aborted and not stopped():
        left = end - clock()
        if left <= 0:
            return False
        sleep(min(slice, left))
    return True


def live_blocked_reason(cfg: Any) -> str:
    """Why live/drive mode must not start here ("" = it may; see make_live in alice/voice/assistant.py).

    Live mode acts on the screen through voice, so the double-Esc kill switch is its emergency stop: it refuses to
    start when the switch is turned off in the config or when the core failed to register its listener (problem).
    A session where the core never tried to start the listener (a bare voice session, tests) is not blocked."""
    if not wanted(cfg):
        return "live/drive mode cannot start: the kill switch is disabled ([safety] kill_switch = false)"
    if global_kill_switch.problem:
        return f"live/drive mode cannot start: {global_kill_switch.problem}"
    return ""


def wanted(cfg: Any) -> bool:
    """[safety] kill_switch: does the double Esc stop her?"""
    safety = ((getattr(cfg, "data", None) or {}).get("safety") or {}) if hasattr(cfg, "data") else {}
    flag = safety.get("kill_switch", True) if isinstance(safety, dict) else True
    return not (flag is False or (isinstance(flag, str) and flag.strip().lower() in ("false", "0", "no", "off", "hayır", "hayir")))


def listen(cfg: Any) -> None:
    """For a process that acts on the screen without the core (the app or the voice alone): Esc twice stops it too."""
    if wanted(cfg) and not global_kill_switch.start_global_listener():
        print(f"[safety] {global_kill_switch.problem}", flush=True)


# The one kill switch of the process (executors, loops, the core and the Stop button all use this one).
global_kill_switch = KillSwitch()
