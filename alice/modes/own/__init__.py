"""ALICE's own mouse and keyboard: she works while the user's pointer and typing stay theirs. On Windows (#1747) in Drive and
Background mode, on Linux X11 (#1827) in Background mode, with a second pointer and keyboard the X server gives her
(alice/modes/own/x11.py), on macOS in Background mode with keys and accessibility presses only (alice/modes/own/mac.py).
What is common to all is in alice/modes/own/base.py; the rest of this text is about Windows.

Windows has one system pointer and one keyboard focus for a desktop, and `SendInput` drives exactly those. This package
doesn't use it. It gives an input to the window it is meant for, by ways Microsoft documents (`Hand`, alice/modes/own/hand.py):

- **message**: mouse and key messages posted to the window under ALICE's pointer, while that window's own thread is told
  that the button or the modifier is down (`AttachThreadInput`, `SetKeyboardState`). Classic Win32, WinForms, Chromium and
  Electron, SDL take these for real input.
- **touch**: a finger of ALICE's own (`InjectSyntheticPointerInput`), with the window kept from coming to the front as it
  goes down. WinUI, UWP and WPF read the pointer from the system and ignore posted messages, and take this.
- **element**: what the thing under the point offers to accessibility software (UI Automation).

Which one an app takes is known by the kind of window it has, and learned: when the screen shows nothing after an input,
the next one in that app goes another way. Some input can't be ALICE's own at all: a drag and drop between two things (the
system follows its one pointer), a game that asks the keyboard itself, Win and Alt+Tab. `NotOwn` says so before anything
is reported as done. In Drive mode the user's real mouse and keyboard then do that one step, under everything Drive checks;
in Background mode it is refused, with the reason.

`drive.driving(ctx)` chooses the hand (`hand_for`); `alice.tools.computer` sends through it (`current`). The stop button,
"dur", double Esc, the safety gate, private apps and "ask before each step" lie in front of both and don't know the difference.
"""

from __future__ import annotations

import atexit
import contextvars
import sys
from contextlib import contextmanager
from typing import Any, Callable, Iterator

STATE_KEY = "own_hand"
sheets: set[int] = set()  # windows of hers that nobody sees: they keep the user's pointer out of the one she presses in


class LetGo(Exception):
    """What was under the button slid away while it was down, so it was let go beside it: nothing was clicked."""


class NotOwn(Exception):
    """This input can't be ALICE's own here; nothing of it was done. system: it is Windows' own, not for a window."""

    def __init__(self, why: str, system: bool = False):
        super().__init__(why)
        self.system = system


# The hand the input of this thread goes through while ALICE sends (set by drive.driving). None: the real mouse and keyboard.
_hand: contextvars.ContextVar[Any] = contextvars.ContextVar("alice_own_hand", default=None)
_real_only: contextvars.ContextVar[bool] = contextvars.ContextVar("alice_real_only", default=False)
_last: Any = None  # the hand that was used last: what the screen showed after an input is told to it (`verdict`)


def wanted(config: Any) -> bool:
    """[drive] own_pointer, on Windows, on macOS and in an X11 session."""
    if sys.platform not in ("win32", "darwin") and not _x11():
        return False
    data = getattr(config, "data", None)
    sec = data.get("drive") if isinstance(data, dict) else None
    value = sec.get("own_pointer", True) if isinstance(sec, dict) else True
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def _x11() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    from alice.modes.own.x11_api import session

    return session()


def _make() -> Any:
    if sys.platform == "win32":
        from alice.modes.own.api import Win32
        from alice.modes.own.hand import Hand

        return Hand(Win32())
    if sys.platform == "darwin":
        from alice.modes.own.mac import MacHand, MacOS

        return MacHand(MacOS())
    from alice.modes.own.x11 import XHand
    from alice.modes.own.x11_api import X11

    return XHand(X11())


def hand_for(ctx: Any) -> Any:
    """The chat's own hand where it has one now: the setting on, on Windows in Drive or Background mode, on macOS and Linux X11 in
    Background mode. Else None."""
    global _last
    config, state = getattr(ctx, "config", None), getattr(ctx, "state", None)
    if not wanted(config):
        _last = None  # turned off meanwhile: where her pointer was says nothing any more
        return None
    if _real_only.get() or not isinstance(state, dict):
        return None
    from alice.modes.policy import current_mode

    mode = current_mode(ctx)
    hand = state.get(STATE_KEY)
    if mode not in (("drive", "background") if sys.platform == "win32" else ("background",)):
        if hand is not None:
            hand.leave()
        return None
    if hand is None:
        try:
            hand = state[STATE_KEY] = _make()
            atexit.register(hand.free)
        except Exception:  # noqa: BLE001 - a system without these calls: the real mouse and keyboard, as before
            return None
    return hand


def current() -> Any:
    """The hand this thread's input goes through right now, or None."""
    return _hand.get()


@contextmanager
def using(hand: Any, borrow: Callable[[], Any] | None) -> Iterator[None]:
    """Input in this block goes through `hand`. borrow(): a context manager round one input with the user's real mouse and
    keyboard, for what can't be ALICE's own; None where that is not allowed (Background mode)."""
    global _last
    _last, hand.borrow = hand, borrow
    hand.begin()
    token = _hand.set(hand)
    try:
        yield
    finally:
        _hand.reset(token)
        try:
            if hand.pointer is not None:
                hand.pointer.over()
            hand.rest()
        finally:
            hand.end()


def turn_over(ctx: Any) -> None:
    """The turn has ended, or was stopped: a pointer of hers that the user can see goes."""
    state = getattr(ctx, "state", None)
    if isinstance(state, dict) and (hand := state.get(STATE_KEY)) is not None:
        hand.leave()


def clean() -> None:
    """At the start of ALICE: the second pointer that one before left behind when it crashed."""
    try:
        if _x11():
            from alice.modes.own.x11_api import X11

            api = X11()
            try:
                api.clean()
            finally:
                api.close()
    except Exception:  # noqa: BLE001 - no X server, no XInput 2: there is none then
        pass


def window_at(at: tuple[float, float] | None) -> tuple[int, str] | None:
    """The window under a point and its title, where only a hand of ALICE's own can tell (macOS, X11)."""
    look = getattr(_last, "window_at", None)
    return look(at) if look is not None else None


@contextmanager
def real_only(ctx: Any, why: str) -> Iterator[None]:
    """A whole call for the real mouse and keyboard: some of it can't be ALICE's own, and it holds together. Refused in Background mode."""
    hand = hand_for(ctx)
    if hand is None:
        yield
        return
    from alice.modes.policy import current_mode

    if current_mode(ctx) == "background":
        from alice.modes.own.pointer import refuse

        raise refuse(why)
    token = _real_only.set(True)
    try:
        yield
    finally:
        _real_only.reset(token)


@contextmanager
def while_it_stands(look: Any) -> Iterator[None]:
    """A click of her own mouse in this block is let go beside the thing (`LetGo`) when that slides away while the button is down.
    With the user's pointer over the same window that needs a sheet between the two, and a menu or a button that shows only under the
    pointer would go away with it. So there it is done only for a thing that has just been seen to slide."""
    hand = _hand.get()
    if hand is None or look is None:
        yield
        return
    hand.stands, hand.slides, hand.many = look.stands, look.check.slides, look.many
    try:
        yield
    finally:
        hand.stands, hand.slides, hand.many = None, False, False


@contextmanager
def real() -> Iterator[None]:
    """Input in this block is the real mouse's and keyboard's."""
    token = _hand.set(None)
    try:
        yield
    finally:
        _hand.reset(token)


def verdict(changed: bool | None) -> None:
    """What the screen showed after the last input: an app that shows nothing gets the next one another way."""
    if _last is not None:
        _last.verdict(changed)


def place() -> tuple[int, int] | None:
    """Where ALICE's own pointer was last: what lies there may be lit up as under any pointer."""
    return _last.at if _last is not None else None


def users_window() -> tuple[int, int, int, int] | None:
    """The window the user is in while ALICE's own hand works in another one. None: they are the same, or there is no hand."""
    return _last.users_window() if _last is not None else None


def wrap(pg: Any) -> Any:
    """pyautogui as the callers know it: its mouse is ALICE's own while a hand is in use."""
    hand = _hand.get()
    if hand is None:
        return pg
    from alice.modes.own.pointer import OwnPointer

    if hand.pointer is None:  # one for the hand: a drag begins, goes on and ends in calls of their own
        hand.pointer = OwnPointer(hand, pg)
    return hand.pointer


def hovers(x: int, y: int) -> None:
    """NotOwn where the thing under the point follows only the real pointer while nothing is pressed."""
    if (hand := _hand.get()) is not None:
        hand.hovers(x, y)


def stroke(send: Callable[[], Any]) -> Any:
    """A stroke that takes several inputs (grip, carry, let go). Where it turns out on the way that it can't be ALICE's own, it is
    taken back, and the real mouse does all of it from the start, at the same pace."""
    hand = _hand.get()
    if hand is None:
        return send()
    hand.whole = True
    try:
        return send()
    except NotOwn as e:
        from alice.modes.own.pointer import borrowed

        hand.rest()
        with borrowed(hand, e):
            return send()
    finally:
        hand.whole = False


def pressed(names: list[str], vks: list[int], seconds: float | None, rest: Any, other: Callable[[], Any]) -> bool:
    """A key or combination by the hand in use. False: there is none, the caller sends it. other(): the real keyboard, for what
    is Windows' own."""
    hand = _hand.get()
    if hand is None:
        return False
    if any(vk >> 8 & 1 for vk in vks) and 0x10 not in vks:
        vks = [0x10, *vks]  # this character is on a key with Shift
    try:
        hand.keys(names, vks, seconds, rest)
    except NotOwn as e:
        from alice.extras.media import KEYS
        from alice.modes.own.pointer import borrowed

        if hand.borrow is None and len(names) == 1 and names[0] in KEYS:  # Background mode: it goes to no window
            with real():
                other()
            return True
        with borrowed(hand, e, keyboard=True):
            other()
    return True


def typed(text: str, pace: float, other: Callable[[], Any]) -> bool:
    """Text by the hand in use. False: there is none, the caller types it."""
    hand = _hand.get()
    if hand is None:
        return False
    try:
        hand.text(text, pace)
    except NotOwn as e:
        from alice.modes.own.pointer import borrowed

        with borrowed(hand, e, keyboard=True):
            other()
    return True


@contextmanager
def quiet(hwnd: Any) -> Iterator[None]:
    """Round an action of UI Automation on this window: it doesn't bring the window to the front, and ALICE's keyboard goes there."""
    hand, hwnd = _hand.get(), int(hwnd or 0)
    if hand is None or not hwnd:
        yield
        return
    with hand.quietly(hwnd):
        yield
