"""What a mouse can do that pyautogui can't: its side buttons, the wheel sideways, and a move by an amount.

A move by an amount goes out as such on Windows and not as a new place: a game or a 3D program that has caught the pointer
reads how far the mouse went and never where it is.
"""

from __future__ import annotations

import sys
from typing import Any

from alice.tools.base import ToolError

SIDE = {"back": 1, "forward": 2}  # Windows' numbers for them
NOTCH = 120
WINDOWS = sys.platform == "win32"
_MOVE, _XDOWN, _XUP, _HWHEEL = 0x0001, 0x0080, 0x0100, 0x1000


def _event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
    """Windows' own mouse event, in one call."""
    import ctypes
    from ctypes import wintypes

    class MouseInput(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class Input(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("mouse", MouseInput)]

    one = Input(0, MouseInput(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))
    ctypes.windll.user32.SendInput(1, ctypes.byref(one), ctypes.sizeof(Input))  # type: ignore[attr-defined]


def press(pg: Any, button: str) -> None:
    if button in SIDE:
        _side(button, _XDOWN)
    else:
        pg.mouseDown(button=button, _pause=False)


def up(pg: Any, button: str, **how: Any) -> None:
    if button in SIDE:
        _side(button, _XUP)
    else:
        pg.mouseUp(button=button, **how)


def _side(button: str, flag: int) -> None:
    if not WINDOWS:
        raise ToolError(f"the {button} button of the mouse can only be pressed on Windows; in a browser or a file window use the keys alt+left "
                        "and alt+right")
    _event(flag, data=SIDE[button])


def sideways(pg: Any, notches: int) -> None:
    """The wheel to the right, or with a minus to the left."""
    if getattr(pg, "own", False) is True:  # ALICE's own mouse (alice/modes/own/)
        pg.hscroll((NOTCH if WINDOWS else 1) * notches)
    elif WINDOWS:  # pyautogui's own turns the wheel down there
        _event(_HWHEEL, data=NOTCH * notches)
    else:
        pg.hscroll(notches * (5 if sys.platform == "darwin" else 1), _pause=False)


def nudge(pg: Any, dx: int, dy: int, button: str = "") -> None:
    """Move by so many pixels from wherever the pointer is."""
    if WINDOWS:
        _event(_MOVE, dx, dy)
    elif button:
        pg.dragRel(dx, dy, button=button, mouseDownUp=False, _pause=False)
    else:
        pg.moveRel(dx, dy, _pause=False)
