"""Real mouse events for a window behind the user's on macOS (#1827). `CGEventPostToPid` delivers them when three things are so
(measured on macOS 15 and 26 with a Cocoa window, TextEdit, Safari, Chrome, Electron and Firefox):

- the event carries the number of the window and the point inside it (`CGEventSetWindowLocation`);
- the app takes itself for the active one. A record sent to its process says so (`SLPSPostEventRecordTo`); the app in front
  hears nothing of it, and the user's typing goes on there;
- its window takes itself for the key window, by two more records. The first click into another one is swallowed.

A left press then brings that window up, as a click does anywhere. The hand puts the windows that lay over it back (mac.py).

Two of these calls aren't documented by Apple, and SkyLight is a private framework: an update of macOS can take them away or change
them. So each is looked up, and whether the app now takes itself for the active one is asked before anything is pressed."""

from __future__ import annotations

import ctypes
import functools
import struct
from typing import Any

FRAMEWORKS = "/System/Library/Frameworks/{0}.framework/{0}"
SKYLIGHT = "/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight"
MOVED, SCROLL_LINE = 5, 1
DOWN, UP, DRAGGED = (1, 3, 25), (2, 4, 26), (6, 7, 27)  # left, right, middle
CLICKS, PRESSURE, BUTTON, PROCESS, WINDOW, ACTIVE, UNDER, HANDLES = 1, 2, 3, 40, 51, 58, 91, 92  # fields of an event
RECORD = 0xF8  # bytes of a record. What lies behind them is read too, as a pointer when it isn't zero


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def _calls() -> tuple[Any, Any, Any]:
    """OSError or AttributeError where one of them is missing."""
    return (ctypes.CDLL(FRAMEWORKS.format("CoreGraphics")).CGEventSetWindowLocation, ctypes.CDLL(FRAMEWORKS.format("ApplicationServices")).GetProcessForPID,
            ctypes.CDLL(SKYLIGHT).SLPSPostEventRecordTo)


@functools.cache
def there() -> bool:
    """Has this macOS the calls?"""
    try:
        return bool(_calls())
    except (OSError, AttributeError):
        return False


class RealEvents:
    """OSError or AttributeError where one of the calls is missing."""

    def __init__(self, quartz: Any) -> None:
        import objc  # type: ignore[import-not-found]

        self.q, self._pointer = quartz, objc.pyobjc_id
        self._place, self._serial, self._record = _calls()
        self._place.argtypes, self._place.restype = [ctypes.c_void_p, _Point], None
        self._serial.argtypes = [ctypes.c_int, ctypes.c_void_p]
        self._record.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._source = quartz.CGEventSourceCreate(quartz.kCGEventSourceStatePrivate)  # the user's buttons and modifiers aren't in it

    def tell(self, pid: int, window: int, active: bool) -> bool:
        """The app takes itself for the active one, or no longer."""
        serial = ctypes.create_string_buffer(8)
        if self._serial(pid, serial):
            return False
        said = [activity(window, active), *([key_window(window, 1), key_window(window, 2)] if active else [])]
        return all(self._record(serial, ctypes.create_string_buffer(r, 2 * RECORD)) == 0 for r in said)

    def mouse(self, pid: int, window: int, kind: int, at: tuple[int, int], inside: tuple[int, int], button: int = 0, clicks: int = 0, flags: int = 0) -> None:
        event = self.q.CGEventCreateMouseEvent(self._source, kind, at, button)
        self.q.CGEventSetIntegerValueField(event, BUTTON, button)
        self.q.CGEventSetDoubleValueField(event, PRESSURE, 1.0 if kind in DOWN + DRAGGED else 0.0)
        self._send(event, pid, window, inside, flags, clicks)

    def wheel(self, pid: int, window: int, at: tuple[int, int], inside: tuple[int, int], up: int, right: int, flags: int = 0) -> None:
        event = self.q.CGEventCreateScrollWheelEvent(self._source, SCROLL_LINE, 2, up, -right)
        self.q.CGEventSetLocation(event, at)
        self._send(event, pid, window, inside, flags)

    def key(self, pid: int, window: int, code: int, flags: int, down: bool) -> None:
        """A shortcut with Command. Without the window's number the app finds nothing to give it to."""
        event = self.q.CGEventCreateKeyboardEvent(self._source, code, down)
        self.q.CGEventSetFlags(event, flags)
        self.q.CGEventSetIntegerValueField(event, WINDOW, window)
        self.q.CGEventPostToPid(pid, event)

    def _send(self, event: Any, pid: int, window: int, inside: tuple[int, int], flags: int, clicks: int = 0) -> None:
        for name, value in ((CLICKS, clicks), (PROCESS, pid), (WINDOW, window), (ACTIVE, 1), (UNDER, window), (HANDLES, window)):
            if name != CLICKS or clicks:
                self.q.CGEventSetIntegerValueField(event, name, value)
        self.q.CGEventSetFlags(event, flags)
        self._place(self._pointer(event), _Point(*inside))
        self.q.CGEventPostToPid(pid, event)


def activity(window: int, active: bool) -> bytes:
    """What the window server itself tells an app when it becomes active or stops being it."""
    return _record_of(window, 0x0D, {0x8A: 1 if active else 2})


def key_window(window: int, part: int) -> bytes:
    """Two parts, 1 and 2: this window has the keyboard now."""
    return _record_of(window, part, {0x3A: 0x10, **dict.fromkeys(range(0x20, 0x30), 0xFF)})


def _record_of(window: int, kind: int, more: dict[int, int]) -> bytes:
    out = bytearray(RECORD)
    out[0x04], out[0x08], out[0x3C:0x40] = RECORD, kind, struct.pack("<I", window)
    for at, value in more.items():
        out[at] = value
    return bytes(out)
