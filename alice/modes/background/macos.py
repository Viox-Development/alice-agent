"""macOS Background executor (issue #1371): act on a bound app through Accessibility, keep the user's app in front.

- the executor is bound to one target, `(pid, process start time)`: a quit app or a pid reused by a new process is
  `target_gone`;
- element actions use the AX API on the target's own elements (`AXPress`, `AXConfirm`, `AXPick`, setting `AXValue`),
  never a click at the element's position;
- a field that has no settable `AXValue` gets its characters as keyboard events posted to the target's process only
  (`CGEventPostToPid`), so the frontmost app never sees them;
- shortcuts with Command, Control, Option and the pointer are never used: `requires_drive_mode`;
- every action reads the frontmost app (`NSWorkspace.frontmostApplication`) and the pointer before and after: a change
  is `focus_stolen` and the user's app is activated again; the target's read-back must show the change, else
  `background_unsupported`.

`Mac` holds the OS calls (pyobjc); tests pass a fake with the same methods.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from alice.modes.background.base import CheckedExecutor, UserState


class Api(Protocol):
    def frontmost_pid(self) -> int: ...
    def cursor(self) -> tuple[int, int]: ...
    def process_started(self, pid: int) -> float: ...
    def post_text_to_pid(self, pid: int, text: str) -> bool: ...
    def activate(self, pid: int) -> bool: ...


@dataclass(frozen=True)
class Target:
    pid: int
    started: float


def bind(api: Api, pid: int) -> Target:
    return Target(pid, api.process_started(pid))


class MacBackgroundExecutor(CheckedExecutor):
    INVOKE = (("invoke", "ax:AXPress"), ("select", "ax:AXPick"))
    VALUE = "ax:AXValue"
    GONE = "the app quit or its process id now belongs to another process"

    def __init__(self, api: Api, target: Target):
        self.api = api
        self.target = target
        self.target_pid = target.pid

    def bound(self) -> bool:
        try:
            return self.api.process_started(self.target.pid) == self.target.started
        except Exception:  # noqa: BLE001 - no such process
            return False

    def user_state(self) -> UserState:
        return (self.api.frontmost_pid(), self.api.cursor())

    def give_back(self, before: UserState) -> None:
        self.api.activate(int(before[0]))

    def type_fallback(self, element: Any, text: str) -> tuple[str, Callable[[], bool]] | None:
        """Keyboard events posted to the target's process only: the element must be the target's focused one."""
        if getattr(element, "focused", False):
            return ("cgevent:PostToPid", lambda: self.api.post_text_to_pid(self.target.pid, text))
        return None


class AxElement:
    """An AXUIElement through the actions the executor uses (no position, no click)."""

    def __init__(self, ref: Any, ax: Any | None = None):
        if ax is None:
            import ApplicationServices as ax  # type: ignore[import-not-found]  # pyobjc; macOS only
        self.ax, self.ref = ax, ref
        err, pid = ax.AXUIElementGetPid(ref, None)
        self.pid = int(pid) if err == 0 else None
        err, names = ax.AXUIElementCopyActionNames(ref, None)
        actions = set(names or []) if err == 0 else set()
        err, settable = ax.AXUIElementIsAttributeSettable(ref, "AXValue", None)
        self.patterns = set()
        if "AXPress" in actions or "AXConfirm" in actions:
            self.patterns.add("invoke")
        if "AXPick" in actions:
            self.patterns.add("select")
        if err == 0 and settable:
            self.patterns.add("set_value")
        err, focused = ax.AXUIElementCopyAttributeValue(ref, "AXFocused", None)
        self.focused = bool(focused) if err == 0 else False
        self._press = "AXPress" if "AXPress" in actions else "AXConfirm"

    def _ok(self, err: int, what: str) -> None:
        if err != 0:
            raise RuntimeError(f"{what} failed (AX error {err})")

    def invoke(self) -> None:
        self._ok(self.ax.AXUIElementPerformAction(self.ref, self._press), self._press)

    def select(self) -> None:
        self._ok(self.ax.AXUIElementPerformAction(self.ref, "AXPick"), "AXPick")

    def set_value(self, text: str) -> None:
        self._ok(self.ax.AXUIElementSetAttributeValue(self.ref, "AXValue", text), "setting AXValue")

    def value(self) -> str:
        err, v = self.ax.AXUIElementCopyAttributeValue(self.ref, "AXValue", None)
        return "" if err != 0 or v is None else str(v)


class Mac:
    """The real calls (macOS only, pyobjc)."""

    def __init__(self) -> None:
        if not sys.platform.startswith("darwin"):  # startswith: pyright would mark the rest unreachable elsewhere
            raise OSError("the macOS Background executor runs on macOS")
        import AppKit  # type: ignore[import-not-found]
        import Quartz  # type: ignore[import-not-found]

        self.appkit, self.quartz = AppKit, Quartz

    def frontmost_pid(self) -> int:
        app = self.appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else 0

    def cursor(self) -> tuple[int, int]:
        p = self.quartz.CGEventGetLocation(self.quartz.CGEventCreate(None))
        return (int(p.x), int(p.y))

    def process_started(self, pid: int) -> float:
        import psutil

        return float(psutil.Process(pid).create_time())

    def post_text_to_pid(self, pid: int, text: str) -> bool:
        q = self.quartz
        for ch in text:
            for down in (True, False):
                ev = q.CGEventCreateKeyboardEvent(None, 0, down)
                q.CGEventKeyboardSetUnicodeString(ev, len(ch), ch)
                q.CGEventSetFlags(ev, 0)  # no modifier the user happens to hold
                q.CGEventPostToPid(pid, ev)
        return True

    def activate(self, pid: int) -> bool:
        app = self.appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return bool(app is not None and app.activateWithOptions_(0))
