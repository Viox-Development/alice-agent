"""Windows Background executor (issue #1370): act on a bound app while the user keeps working in another one.

Freefall's lessons (#747, #2404): UI Automation patterns can activate the target window, and an app can ignore
posted messages without a trace. So nothing here is trusted on its word:

- the executor is bound to one target, `(pid, process creation time, hwnd)`: a window that now belongs to another
  process, or a pid reused by a new process, is `target_gone`;
- an element action goes through the element's accessible object (`UiaElement`: its default action, its selection, its
  value). The patterns made for it (Invoke, Toggle, Value.SetValue) are not called: before each of them UI Automation
  gives the element the keyboard, and that brings its window to the front (#1832: 50 of 50 times). A classic button
  gets BM_CLICK;
- a click, text or wheel with no such pattern goes as a message (`PostMessageW`: WM_LBUTTONDOWN/UP, WM_CHAR,
  WM_MOUSEWHEEL) to a window that is verified to belong to the target's process;
- shortcuts with Ctrl, Alt or the Windows key, and the real pointer, are never used: `requires_drive_mode`;
- every action is checked: the foreground window and the cursor position are read before and after (a change is
  `focus_stolen`, the foreground is given back), and the target's own read-back must show the change, else
  `background_unsupported` (modern Notepad drops WM_CHAR: never a false "ok").

`Win32` holds the few OS calls; tests pass a fake with the same methods.
"""

from __future__ import annotations

import re
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from alice.modes.background import UNSUPPORTED, BackgroundResult
from alice.modes.background.base import (  # noqa: F401 - re-exported for callers of this module
    MODIFIERS,
    UIA_TIMEOUT,
    CheckedExecutor,
    UserState,
    check_focus_preserved,
    has_modifier,
)

WM_CHAR = 0x0102
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
WM_MOUSEWHEEL = 0x020A
MK_LBUTTON = 0x0001
WHEEL_DELTA = 120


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


def _lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


class WinBackgroundExecutor(CheckedExecutor):
    """Background actions on one bound Windows target (see CheckedExecutor for elements and read_back)."""

    INVOKE = (("invoke", "msaa:DefaultAction"), ("toggle", "msaa:DefaultAction"), ("select", "msaa:Select"))
    VALUE = "msaa:Value"
    GONE = "the window no longer belongs to the bound process"

    def __init__(self, api: Api, target: Target):
        self.api = api
        self.target = target
        self.target_pid = target.pid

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

    def user_state(self) -> UserState:
        return (self.api.foreground(), self.api.cursor())

    def give_back(self, before: UserState) -> None:
        self.api.set_foreground(before[0])

    def type_fallback(self, element: Any, text: str) -> tuple[str, Callable[[], bool]] | None:
        """WM_CHAR to the element's own window, when that window belongs to the target."""
        hwnd = int(getattr(element, "handle", 0) or 0)
        if hwnd and self.owns(hwnd):
            return ("message:WM_CHAR", lambda: all(self.api.post(hwnd, WM_CHAR, ord(ch), 1) for ch in text))
        return None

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
    """A pywinauto UIA wrapper seen through the actions the executor uses (never click_input or type_keys, which drive
    the real pointer and keyboard). UI Automation's patterns say what the element can do; it is done through the
    LegacyIAccessible pattern, the one that acts without giving the element the keyboard first."""

    def __init__(self, wrapper: Any, api: Any = None):
        self.w, self.api = wrapper, api
        info = wrapper.element_info
        self.handle = int(getattr(info, "handle", 0) or 0)
        self.pid = int(getattr(info, "process_id", 0) or 0) or None
        self.raw = getattr(info, "element", None)
        has = {name for name, pattern in _METHODS.items() if _supports(self.raw, pattern)}
        self.patterns = has if _supports(self.raw, "LegacyIAccessible") else set()
        if "toggle" in has and ("select" in has or _supports(self.raw, "ExpandCollapse")):
            self.patterns.discard("toggle")  # a line of a tree with a box: its default action is not the box

    def _do(self, act: Callable[[Any], Any]) -> None:
        if not self.raw.CurrentIsEnabled:
            raise RuntimeError(DISABLED)
        acc = _legacy(self.raw)
        try:
            _in_time(lambda: act(acc))
        except Exception as e:  # noqa: BLE001 - a COMError, which says it with a number
            if getattr(e, "hresult", None) == NOT_ENABLED:
                raise RuntimeError(DISABLED) from None
            raise

    def _press(self) -> None:
        if self.handle and self.api is not None and _BUTTON.match(str(self.raw.CurrentClassName or "")):
            # Posted, a button of Windows' own can open a dialog and the call is over all the same
            if not self.raw.CurrentIsEnabled:
                raise RuntimeError(DISABLED)
            if not self.api.post(self.handle, BM_CLICK, 0, 0):
                raise RuntimeError("Windows let nothing through to it: the app runs as administrator, or it has closed")
            return
        if not _legacy(self.raw).CurrentDefaultAction:
            raise RuntimeError("the element names no action that can be done without bringing its window to the front")
        self._do(lambda acc: acc.DoDefaultAction())

    invoke = toggle = _press

    def select(self) -> None:
        if self.raw.CurrentControlType == RADIO_BUTTON:
            return self._press()
        self._do(lambda acc: acc.Select(SELFLAG_TAKESELECTION))

    def selected(self) -> bool:
        return bool(self.w.iface_selection_item.CurrentIsSelected)

    def set_value(self, text: str) -> None:
        if self.w.iface_value.CurrentIsReadOnly:
            raise RuntimeError("the field is read-only")
        self._do(lambda acc: acc.SetValue(text))


def _legacy(element: Any) -> Any:
    from alice import uia

    uia.ready()
    from pywinauto.uia_defines import IUIA

    return element.GetCurrentPattern(LEGACY_PATTERN).QueryInterface(IUIA().UIA_dll.IUIAutomationLegacyIAccessiblePattern)


def _on_a_thread_of_its_own() -> None:
    try:
        import comtypes  # type: ignore[import-not-found,import-untyped]

        comtypes.CoInitializeEx(0)  # COINIT_MULTITHREADED, as UI Automation wants it of its clients
    except Exception:  # noqa: BLE001 - no COM here (a test), or the thread has it already
        pass


def _in_time(call: Callable[[], Any]) -> None:
    """The call, waited for ANSWERS seconds at most: some apps come back only when the dialog the button opened is closed,
    and UI Automation would wait a minute for that. Raises a timeout then, which says that it may have been done."""
    failed: list[BaseException] = []

    def run() -> None:
        try:
            _on_a_thread_of_its_own()
            call()
        except BaseException as e:  # noqa: BLE001 - told to the thread that waits
            failed.append(e)

    t = threading.Thread(target=run, name="alice-background-act", daemon=True)
    t.start()
    t.join(ANSWERS)
    if t.is_alive():
        e = TimeoutError("the app has not answered yet; it may have opened a dialog")
        e.hresult = UIA_TIMEOUT  # type: ignore[attr-defined]
        raise e
    if failed:
        raise failed[0]


def _supports(element: Any, pattern: str) -> bool:
    try:
        return bool(element.GetCurrentPropertyValue(_PATTERN_AVAILABLE[pattern]))
    except Exception:  # noqa: BLE001 - no such element or property: treat as absent
        return False


DISABLED = ("the element takes nothing now: it is disabled, or it is in a browser's page while other windows cover all of it "
            "or it is minimized. If a part of that window can be seen, this works")
ANSWERS = 2.0  # s for an app to come back from an action
NOT_ENABLED = -2147220992  # UIA_E_ELEMENTNOTENABLED
BM_CLICK = 0x00F5
_BUTTON = re.compile(r"(WindowsForms\d+\.)?Button(\.|$)", re.IGNORECASE)  # the class of a window that is a button
LEGACY_PATTERN, RADIO_BUTTON, SELFLAG_TAKESELECTION = 10018, 50013, 2
_METHODS = {"invoke": "Invoke", "toggle": "Toggle", "set_value": "Value", "select": "SelectionItem"}
# UIA_Is<Pattern>PatternAvailablePropertyId
_PATTERN_AVAILABLE = {"ExpandCollapse": 30028, "Invoke": 30031, "SelectionItem": 30036, "Toggle": 30041, "Value": 30043,
                      "LegacyIAccessible": 30090}
