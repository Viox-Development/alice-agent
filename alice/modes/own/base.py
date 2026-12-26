"""What a hand of ALICE's own is on every system, apart from how an input is sent. The Windows one is alice/modes/own/hand.py, the
one for X11 alice/modes/own/x11.py; both are used through alice/modes/own/__init__.py."""

from __future__ import annotations

import time
from typing import Any, Callable

from alice.modes.own import NotOwn
from alice.tools.base import ToolError

CORNER_LOOKS = 12  # looks, 0.05 s apart, for which the user's pointer has to stay in a corner
SHOWN_EVERY = 0.04  # s between two places of the pointer on the HUD


class OwnHand:
    HOLDS = {"shift": 0x10, "ctrl": 0x11, "alt": 0x12}  # what she can keep down while she does something else

    def __init__(self, api: Any, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 show: Callable[[int, int], Any] | None = None):
        self.api, self.clock, self.sleep = api, clock, sleep
        self.show = show or _show
        self.borrow: Callable[[], Any] | None = None
        self.pointer: Any = None  # pyautogui as this hand (alice/modes/own/pointer.py)
        self.at: tuple[int, int] | None = None  # where ALICE's pointer is
        self.window = 0  # the top window of her last click: her keyboard goes there
        self.whole = False  # a stroke is under way that the real mouse would do again from the start (own.stroke)
        self._worked = 0  # the top window of her last input, mouse or keyboard
        self._grip: dict[str, int] = {}  # keys that stay down through the inputs that come (alice/tools/held.py)
        self._down: dict[str, Any] | None = None  # a press that hasn't ended
        self.stands: Callable[[], bool] | None = None  # while the button of a click is down: is what it went down on still there?
        self.slides = False  # it has just been seen to slide
        self.many = False  # others look like it: the button that every row has
        self._corner = True  # a pointer that already rests in a corner is no emergency stop
        self._shown = 0.0

    def _emergency(self) -> None:
        """The user's pointer pushed into a corner of the screen, and held there, stops ALICE on this way too. Only passing through one
        is their own work: the button that closes a window is there."""
        def cornered() -> bool:
            x, y = self.api.cursor()
            return any(abs(x - cx) <= 1 and abs(y - cy) <= 1 for cx, cy in self.api.corners())

        there = cornered()
        for _i in range(0 if self._corner or not there else CORNER_LOOKS):
            self.sleep(0.05)
            if not (there := cornered()):
                break
        if there and not self._corner:
            self._corner = True
            from alice.tools.computer import _pyautogui

            with _real():
                raise _pyautogui().FailSafeException("the mouse is in a corner of the screen")
        self._corner = there

    def _moved(self, x: int, y: int, show: bool = True) -> None:
        """show: false for a click, whose place the HUD shows already (views.Aim)."""
        self.at = (int(x), int(y))
        if show and self.clock() - self._shown >= SHOWN_EVERY:
            self._shown = self.clock()
            self.show(int(x), int(y))

    def held_now(self) -> list[str]:
        return list(self._grip)

    def mouse_up(self) -> None:
        raise NotImplementedError

    def begin(self) -> None:
        """A step of hers begins."""

    def end(self) -> None:
        """It is over, after `rest`."""

    def rest(self) -> None:
        """Nothing stays down when a step is over, however it ended."""
        if self._down is not None:
            try:
                self.mouse_up()
            except (NotOwn, ToolError):
                pass  # not hers to let go any more

    def leave(self) -> None:
        """Her turn is over: nothing of hers stays on the user's screen."""


def _real() -> Any:
    from alice.modes import own

    return own.real()


def _show(x: int, y: int) -> None:
    """ALICE's pointer on the screen goes where her input goes."""
    from alice.hud import views

    try:
        views.pointer_at(x, y)
    except Exception:  # noqa: BLE001 - a picture: no HUD, no pointer
        pass


def alices(title: str) -> bool:
    import re

    return re.search(r"\bALICE\b", title) is not None
