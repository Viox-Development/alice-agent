"""Windows Background executor (issue #1370): act on a bound app while the user keeps working in another one.

Freefall's lessons (#747, #2404): UI Automation patterns can activate the target window, and an app can ignore
posted messages without a trace. So nothing here is trusted on its word:

- the executor is bound to one target, `(pid, process creation time, hwnd)`: a window that now belongs to another
  process, or a pid reused by a new process, is `target_gone`;
- an element action goes through a non-activating pattern (Invoke, Toggle, Value.SetValue, SelectionItem.Select);
  a click, text or wheel with no such pattern goes as a message (`PostMessageW`: WM_LBUTTONDOWN/UP, WM_CHAR,
  WM_MOUSEWHEEL) to a window that is verified to belong to the target's process;
- shortcuts with Ctrl, Alt or the Windows key, and the real pointer, are never used: `requires_drive_mode`;
- every action is checked: the foreground window and the cursor position are read before and after (a change is
  `focus_stolen`, the foreground is given back), and the target's own read-back must show the change, else
  `background_unsupported` (modern Notepad drops WM_CHAR: never a false "ok").

`Win32` holds the few OS calls; tests pass a fake with the same methods.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from alice.modes.background import FOCUS_STOLEN, OK, REQUIRES_DRIVE, TARGET_GONE, UNSUPPORTED, BackgroundResult

WM_CHAR = 0x0102
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
WM_MOUSEWHEEL = 0x020A
MK_LBUTTON = 0x0001
WHEEL_DELTA = 120
MODIFIERS = ("ctrl", "control", "alt", "win", "windows", "cmd", "command", "super", "meta")


class Api(Protocol):
    def foreground(self) -> int: ...
    def cursor(self) -> tuple[int, int]: ...
    def window_pid(self, hwnd: int) -> int: ...
    def process_started(self, pid: int) -> float: ...
    def post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool: ...
    def set_foreground(self, hwnd: int) -> bool: ...


@dataclass(frozen=True)
class Target:
    pid: int
    started: float  # the process's creation time: a reused pid has another one
    hwnd: int


def bind(api: Api, hwnd: int) -> Target:
    pid = api.window_pid(hwnd)
    return Target(pid, api.process_started(pid), hwnd)


def check_focus_preserved(before: tuple[int, tuple[int, int]], after: tuple[int, tuple[int, int]]) -> str:
    """Empty when the foreground window and the cursor are where they were, else what moved."""
    moved = []
    if before[0] != after[0]:
        moved.append("the foreground window changed")
    if before[1] != after[1]:
        moved.append("the mouse pointer moved")
    return "; ".join(moved)


def has_modifier(keys: str) -> bool:
    parts = [p.strip().lower() for p in str(keys or "").replace("-", "+").split("+")]
    return any(p in MODIFIERS for p in parts)


def _lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


class WinBackgroundExecutor:
    """Background actions on one bound target. element: a UI Automation element of the target (pywinauto wrapper or
    anything with the pattern methods below); read_back(): the state to compare before and after (a value, a label,
    a selection), so an action that changed nothing is never reported as done."""

    def __init__(self, api: Api, target: Target):
        self.api = api
        self.target = target

    # ------------------------------------------------------------------ guards
    def bound(self) -> bool:
        try:
            pid = self.api.window_pid(self.target.hwnd)
            return pid == self.target.pid and self.api.process_started(pid) == self.target.started
        except Exception:  # noqa: BLE001 - the window is gone
            return False

    def owns(self, hwnd: int) -> bool:
        try:
            return self.api.window_pid(hwnd) == self.target.pid
        except Exception:  # noqa: BLE001
            return False

    def mine(self, element: Any) -> bool:
        """An element whose process is known must be the target's (a UIA wrapper carries it)."""
        pid = getattr(element, "pid", None)
        return pid is None or int(pid) == self.target.pid

    def _checked(self, how: str, act: Callable[[], bool], read_back: Callable[[], Any] | None) -> BackgroundResult:
        if not self.bound():
            return BackgroundResult(TARGET_GONE, how, "the window no longer belongs to the bound process")
        before_state = read_back() if read_back is not None else None
        user = (self.api.foreground(), self.api.cursor())
        try:
            sent = act()
        except Exception as e:  # noqa: BLE001 - a pattern the element doesn't have, a COM error
            return BackgroundResult(UNSUPPORTED, how, f"{type(e).__name__}: {e}")
        after = (self.api.foreground(), self.api.cursor())
        moved = check_focus_preserved(user, after)
        if moved:
            if after[0] != user[0]:
                self.api.set_foreground(user[0])  # give the user's window back
            return BackgroundResult(FOCUS_STOLEN, how, moved)
        if not sent:
            return BackgroundResult(UNSUPPORTED, how, "the action was not delivered")
        if read_back is not None and read_back() == before_state:
            return BackgroundResult(UNSUPPORTED, how, "the app shows no change: it ignores background input")
        return BackgroundResult(OK, how)

    # ------------------------------------------------------------------ element actions (UI Automation patterns)
    def invoke(self, element: Any, read_back: Callable[[], Any] | None = None) -> BackgroundResult:
        """A button, a link, a menu item: Invoke, else Toggle, else SelectionItem.Select. Never a real click."""
        if not self.mine(element):
            return BackgroundResult(UNSUPPORTED, "", "the element belongs to another app")
        for name, how in (("invoke", "uia:Invoke"), ("toggle", "uia:Toggle"), ("select", "uia:SelectionItem")):
            fn = _pattern(element, name)
            if fn is not None:
                return self._checked(how, lambda fn=fn: (fn(), True)[1], read_back)
        return BackgroundResult(UNSUPPORTED, "", "the element has no Invoke, Toggle or SelectionItem pattern")

    def set_text(self, element: Any, text: str, read_back: Callable[[], Any] | None = None) -> BackgroundResult:
        """Value.SetValue, else WM_CHAR to the element's own window (when it belongs to the target)."""
        if not self.mine(element):
            return BackgroundResult(UNSUPPORTED, "", "the element belongs to another app")
        fn = _pattern(element, "set_value")
        if fn is not None:
            return self._checked("uia:Value", lambda: (fn(text), True)[1], read_back)
        hwnd = int(getattr(element, "handle", 0) or 0)
        if hwnd and self.owns(hwnd):
            return self._checked(
                "message:WM_CHAR", lambda: all(self.api.post(hwnd, WM_CHAR, ord(ch), 1) for ch in text), read_back
            )
        return BackgroundResult(UNSUPPORTED, "", "no Value pattern and no window of the target to send characters to")

    # ------------------------------------------------------------------ window messages
    def click(self, hwnd: int, x: int, y: int, read_back: Callable[[], Any] | None = None) -> BackgroundResult:
        """A left click at (x, y) in hwnd's client area, as messages: the real pointer stays where it is."""
        if not self.owns(hwnd):
            return BackgroundResult(UNSUPPORTED, "message:click", "the window does not belong to the target")
        lp = _lparam(x, y)
        return self._checked(
            "message:click",
            lambda: self.api.post(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp) and self.api.post(hwnd, WM_LBUTTONUP, 0, lp),
            read_back,
        )

    def scroll(self, hwnd: int, notches: int, read_back: Callable[[], Any] | None = None) -> BackgroundResult:
        if not self.owns(hwnd):
            return BackgroundResult(UNSUPPORTED, "message:wheel", "the window does not belong to the target")
        wparam = ((int(notches) * WHEEL_DELTA) & 0xFFFF) << 16
        return self._checked("message:wheel", lambda: self.api.post(hwnd, WM_MOUSEWHEEL, wparam, 0), read_back)

    def keys(self, keys: str) -> BackgroundResult:
        """Shortcuts act on whatever window has the keyboard: never in the background."""
        if has_modifier(keys):
            return BackgroundResult(REQUIRES_DRIVE, "", f"'{keys}' is a shortcut; it needs Drive mode")
        return BackgroundResult(REQUIRES_DRIVE, "", "keys go to the focused window; they need Drive mode")


class Win32:
    """The real calls (Windows only)."""

    def __init__(self) -> None:
        if not sys.platform.startswith("win"):  # startswith: pyright would mark the rest unreachable elsewhere
            raise OSError("the Windows Background executor runs on Windows")
        import ctypes
        from ctypes import wintypes

        self._ct, self._wt = ctypes, wintypes
        self.user32 = ctypes.windll.user32  # type: ignore[attr-defined]  # Windows only

    def foreground(self) -> int:
        return int(self.user32.GetForegroundWindow() or 0)

    def cursor(self) -> tuple[int, int]:
        pt = self._wt.POINT()
        self.user32.GetCursorPos(self._ct.byref(pt))
        return (int(pt.x), int(pt.y))

    def window_pid(self, hwnd: int) -> int:
        pid = self._wt.DWORD()
        if not self.user32.GetWindowThreadProcessId(self._wt.HWND(hwnd), self._ct.byref(pid)):
            raise OSError(f"no window {hwnd}")
        return int(pid.value)

    def process_started(self, pid: int) -> float:
        import psutil

        return float(psutil.Process(pid).create_time())

    def post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        return bool(
            self.user32.PostMessageW(self._wt.HWND(hwnd), msg, self._wt.WPARAM(wparam), self._wt.LPARAM(lparam))
        )

    def set_foreground(self, hwnd: int) -> bool:
        return bool(self.user32.SetForegroundWindow(self._wt.HWND(hwnd)))


class UiaElement:
    """A pywinauto UIA wrapper seen through the patterns the executor uses (never click_input or type_keys, which
    drive the real pointer and keyboard)."""

    def __init__(self, wrapper: Any):
        self.w = wrapper
        info = wrapper.element_info
        self.handle = int(getattr(info, "handle", 0) or 0)
        self.pid = int(getattr(info, "process_id", 0) or 0) or None
        raw = getattr(info, "element", None)
        self.patterns = {name for name, pattern in _METHODS.items() if _supports(raw, pattern)}

    def invoke(self) -> None:
        self.w.iface_invoke.Invoke()

    def toggle(self) -> None:
        self.w.iface_toggle.Toggle()

    def select(self) -> None:
        self.w.iface_selection_item.Select()

    def set_value(self, text: str) -> None:
        self.w.iface_value.SetValue(text)


def _pattern(element: Any, name: str) -> Callable[..., Any] | None:
    """element.<name> when the element has that pattern (an element that lists its patterns must list it)."""
    fn = getattr(element, name, None)
    allowed = getattr(element, "patterns", None)
    if not callable(fn) or (allowed is not None and name not in allowed):
        return None
    return fn


def _supports(element: Any, pattern: str) -> bool:
    try:
        return bool(element.GetCurrentPropertyValue(_PATTERN_AVAILABLE[pattern]))
    except Exception:  # noqa: BLE001 - no such element or property: treat as absent
        return False


_METHODS = {"invoke": "Invoke", "toggle": "Toggle", "set_value": "Value", "select": "SelectionItem"}
# UIA_Is<Pattern>PatternAvailablePropertyId
_PATTERN_AVAILABLE = {"Invoke": 30031, "Toggle": 30041, "Value": 30043, "SelectionItem": 30036}
