"""Did a drag pick the thing up?

A press, a move and a release are three things to a program, and it answers them in its own time. When a page is busy for a
moment, the button is up again before drag and drop has begun: the thing stays where it was, and nothing says so. One card
of eight was lost that way now and then, and the step came back as done.

Windows runs drag and drop itself, for every program, and while it does, the mouse belongs to a window of its own. So it can
be seen whether something is being carried. Lines, sliders and windows that are moved are not carried in this sense.

The first thing of a call is the hard one: nothing has shown yet that things are carried here at all. But a line, a slider and a
window can be seen where the mouse went, while the button is still down. Where nothing is to be seen there, it is waited for
too. A game that is swiped looks the same, so a window in which that wait was for nothing does not get it again."""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

CARRIER = "CLIPBRDWNDCLASS"  # the window that holds the mouse while Windows carries something
LATE = 1.0  # s at most until a thing is picked up, once another one of the same call was
SHOWN = 0.2  # s over the place where it goes, after it was picked up: that place has to say that it takes it, or it is not put down there.
# With 0.05 a page that took 0.1 s to say so lost more than half of its cards
NUDGE = (6, 12, 6, 0)  # px beside it: the place hears of a thing only when the mouse moves, and by then the mouse may already be there
LET_GO = 0.5  # s at most until it is put down, before the next one is taken


class _Gui(ctypes.Structure):
    """GUITHREADINFO"""

    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("active", wintypes.HWND), ("focus", wintypes.HWND),
                ("capture", wintypes.HWND), ("menu", wintypes.HWND), ("moved", wintypes.HWND), ("caret", wintypes.HWND),
                ("at", wintypes.RECT)]


IDLE: set[int] = set()  # windows in which a first thing was waited for and nothing was picked up


def in_front() -> int:
    """The window in front, 0 where that can't be told."""
    return int(ctypes.windll.user32.GetForegroundWindow() or 0) if sys.platform == "win32" else 0


def carrying() -> bool | None:
    """Is something being carried by drag and drop right now? None where that can't be seen."""
    if sys.platform != "win32":
        return None
    user32, gui = ctypes.windll.user32, _Gui()
    gui.size = ctypes.sizeof(gui)
    if not user32.GetGUIThreadInfo(0, ctypes.byref(gui)):  # of the window in front
        return None
    if not gui.capture:
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(wintypes.HWND(gui.capture), name, 64)
    return name.value == CARRIER


@dataclass
class Carry:
    """The things that one call moves, one after another."""

    picked: int = 0  # that were seen to be picked up
    left: list[int] = field(default_factory=list)  # steps that weren't
    look: Callable[[], Any] | None = None  # a picture of the screen
    shows: Callable[[Any, tuple[int, int]], bool] | None = None  # is there anything new at the point since that picture?

    def before(self) -> Any:
        """Right before the press: the picture that tells later whether the drag shows anything. None: it isn't needed."""
        if self.look is None or self.picked or len(self.left) >= 3 or carrying() is None or in_front() in IDLE:
            return None
        return self.look()

    def hold(self, step: int, grip: float, rest: Any, nudge: Any, was: Any = None, at: tuple[int, int] = (0, 0)) -> bool:
        """Over the place where it goes, with the button still down: `grip` seconds, or until it was picked up.
        After three that weren't, the call has other things to drag too, and none of them waits longer. `was`: the picture from
        `before`, `at`: where the mouse is now."""
        start, longer = time.monotonic(), False
        end = start + (LATE if self.picked and len(self.left) < 3 else grip)
        while not (carried := carrying()):
            if time.monotonic() >= end:
                if longer or was is None or self.shows is None or self.shows(was, at):
                    break
                longer, end = True, start + max(LATE, grip)
            if carried is None:
                rest(start + grip)
                return False
            rest(time.monotonic() + 0.01)
        if not carried:
            self.left.append(step)
            if longer:
                IDLE.add(in_front())
            return False
        self.picked += 1
        IDLE.discard(in_front())
        for px in NUDGE:
            nudge(px)
            rest(time.monotonic() + 0.015)
        rest(time.monotonic() + SHOWN)
        return True

    @staticmethod
    def put_down(rest: Any) -> None:
        """The next press waits until this one has arrived."""
        end = time.monotonic() + LET_GO
        while carrying() and time.monotonic() < end:
            rest(time.monotonic() + 0.005)

    def missed(self) -> str:
        """What to tell about those that stayed where they were, "" when there are none. A call that carried nothing at all
        drew lines or moved a slider."""
        if not self.picked or not self.left:
            return ""
        which = f"step {self.left[0]} was" if len(self.left) == 1 else f"steps {', '.join(map(str, self.left))} were"
        return f"{which} not picked up, while the others were. Look at the picture and move again only what is still in its old place"
