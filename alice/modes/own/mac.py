"""ALICE's own hand on macOS (#1827), in Background mode. The user's pointer, typing and app in front stay as they are.

macOS gives a mouse event only to the app under the one system pointer, and drops one that is simply posted to a process. So:

- a click presses what lies under the point through Accessibility (`AXPress`): nothing on the screen changes but what it does;
- what Accessibility can't press at that point, a click into a field, a double or middle click, the wheel, hovering, a drag and Command
  shortcuts are real events (mac_events.py). The app takes itself for the active one meanwhile, for a tenth of a second or as long
  as a drag lasts. That rests on calls Apple doesn't document: where they are missing or have no effect, these are refused
  (`NotOwn`), and a field gets the caret through Accessibility (`AXFocused`);
- a right click is refused: the menu it opens takes the user's keyboard;
- keys and text go as keyboard events to the process of that window, which need none of that."""

from __future__ import annotations

import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from alice.modes.own import NotOwn
from alice.modes.own.base import OwnHand, alices
from alice.modes.own.mac_events import DOWN, DRAGGED, MOVED, UP, RealEvents
from alice.tools.base import ToolError

# Virtual key codes (HIToolbox/Events.h). They name places of an ANSI keyboard; a letter also carries its character
KEYS = {"enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "escape": 53, "esc": 53, "delete": 117, "home": 115, "end": 119, "pageup": 116,
        "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
        "f9": 101, "f10": 109, "f12": 111}
LETTERS = dict(zip("asdfghzxcv", range(10))) | {"b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37,
                                                "j": 38, "k": 40, "n": 45, "m": 46}
SHIFT, CTRL, ALT, CMD = 0x20000, 0x40000, 0x80000, 0x100000
FN = 0x800000 | 0x200000  # a real keyboard sets these with the arrows and the keys beside them
MODIFIERS = {"shift": SHIFT, "ctrl": CTRL, "alt": ALT, "option": ALT}
ARROWS = frozenset({"left", "right", "up", "down"})
FAR = ARROWS | {"home", "end", "pageup", "pagedown", "delete"}
COMMAND = frozenset({"command", "cmd", "win", "winleft", "winright"})
SYSTEM_KEYS = frozenset({"capslock", "fn", "f11", "volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack", "stop", "sleep", "printscreen"})
FIELDS = frozenset({"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"})
PRESSES = frozenset({"AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXTab"})
WHOLE = frozenset({"AXApplication", "AXWindow", "AXSheet", "AXWebArea", "AXScrollArea"})  # nothing above these is the thing under the point
PICTURES = frozenset({"AXImage", "AXCanvas"})
ICON = 64  # px: in a picture that is larger both ways it matters where it is pressed (a canvas, a map)
PARENTS = 6  # looked at: the words on a button are a thing of their own
STAYS_MINE = 60.0  # s the window ALICE clicked last has her keyboard
ANSWERS = 0.6  # s an app has to say what lies at a point: Chromium gives its last answer first and looks meanwhile
FOCUS = 0.5  # s a field has to say that it has the caret
PRESS, PACE = 0.02, 0.004  # s a key is down; s for a character
CARET = 1.5  # s an app has to say where the caret is
WAKES = 3.0  # s Chromium has to build all of a page's accessibility
READS = 2.0  # s for the app to show what was typed
FRONT = 0.4  # s after a press in which an app that came to the front is sent back
ACTIVE = 0.3  # s an app has to take itself for the active one
OVER, HELD, AFTER = 0.03, 0.03, 0.1  # s between coming over a thing and pressing it; a button is down; the app gets for it before it is inactive again
UP_COMES = 0.08  # s after a press in which its window may come up over the user's
MENU = 0.25  # s an app has to open a menu, which takes the user's keyboard
LIST = 1.0  # s the same for a thing that says it opens a list
NOTCHES, LINES = 60, 3  # of the wheel in one input; lines in a notch
BUTTONS = {"left": 0, "right": 1, "middle": 2}
NOT_REAL = "is only for the user's own mouse and keyboard on this Mac"
# Measured in TextEdit and Chrome: some menus open only after a second or more, and letters the user typed then went into the app or were lost
NO_MENUS = "a right click opens a menu, and on macOS that takes the user's keyboard; look for a button or a shortcut that does the same"
MENU_ROLES = frozenset({"AXPopUpButton", "AXMenuButton"})


@dataclass(frozen=True)
class Window:
    number: int
    pid: int
    title: str
    rect: tuple[int, int, int, int]
    app: str = ""


@dataclass
class Thing:
    """What accessibility says lies at a point, or has the caret."""

    ref: Any
    role: str = ""
    subrole: str = ""
    name: str = ""
    actions: frozenset[str] = field(default_factory=frozenset)
    rect: tuple[int, int, int, int] | None = None  # None: the app doesn't say

    def holds(self, x: int, y: int) -> bool:
        return self.rect is None or self.rect[0] <= x < self.rect[2] and self.rect[1] <= y < self.rect[3]

    def around(self, other: Thing) -> bool:
        """Is this the page or the window that the other thing is in, and not a thing beside it?"""
        if self.role in FIELDS or self.rect is None or other.rect is None:
            return self.role in WHOLE
        return self.holds(other.rect[0], other.rect[1]) and self.holds(other.rect[2] - 1, other.rect[3] - 1)


class _Refused(NotOwn):
    """It was tried: an app answered a press with an error, or a clicked field took no caret."""


class MacHand(OwnHand):
    only_hers = True

    def __init__(self, api: Any, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 show: Callable[[int, int], Any] | None = None):
        super().__init__(api, clock, sleep, show)
        self._window_since = 0.0
        self._front_then = 0
        self._woken: set[int] = set()  # browsers asked for all of their accessibility
        self._caret: tuple[int, Thing] | None = None  # the field she clicked, and its window
        self._silent = 0  # its window, when the app says neither that it has the caret nor that it has lost it
        self._struck = 0  # the window of her last real click: where nothing says that it has the caret (a canvas), it may have it

    def free(self) -> None:
        self.mouse_up()
        self._grip.clear()
        while self._woken:  # it costs a browser time as long as it is on
            self.api.wake(self._woken.pop(), False)

    leave = free

    # ------------------------------------------------------------------ mouse
    def move(self, x: int, y: int) -> None:
        """Her pointer on the HUD; the app hears of it while a button is down, or when it is to see it (`hovers`)."""
        self._emergency()
        x, y = int(x), int(y)
        if (d := self._down) is not None:
            d["at"] = x, y
            self._send(d["window"], DRAGGED[d["button"]], x, y, d["button"], 1)
        self._moved(x, y)

    def hovers(self, x: int, y: int) -> None:
        self._emergency()
        window = self._window_there(x, y)
        with self._active(window, "hovering"):
            self._send(window, MOVED, x, y)
        self._moved(x, y)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, interval: float = 0.0) -> None:
        x, y = int(x), int(y)
        if clicks <= 0:
            return self.move(x, y)
        self._emergency()
        if button == "right":
            raise NotOwn(NO_MENUS)
        window = self._window_there(x, y)
        if button == "left" and clicks == 1 and not self._grip:
            try:
                return self._press(window, x, y)
            except _Refused:
                raise  # it may have done something all the same: not a second time
            except NotOwn:
                if not self._can(window):
                    raise
        kind = "a double click" if clicks > 1 else "a middle click" if button == "middle" else f"a click with {'+'.join(self._grip)}" if self._grip else "this click"
        with self._active(window, kind) as front:
            self._moved(x, y, show=False)
            self._send(window, MOVED, x, y)
            self.sleep(OVER)
            for n in range(1, clicks + 1):
                self._strike(window, x, y, BUTTONS[button], n)
                if n < clicks:
                    self.sleep(max(interval - HELD, OVER))
            self._caret, self._silent, self._struck = None, 0, window.number
            self._mine(window, front)
            self._no_menu(window)

    def _window_there(self, x: int, y: int) -> Window:
        window = self.api.window_at(x, y)
        if window is None:
            raise NotOwn("there is no window at that point")
        return window

    def _press(self, window: Window, x: int, y: int) -> None:
        """Through Accessibility: nothing but the thing itself hears of it."""
        front = self.api.active_pid()
        thing = self._pressable(window, x, y)
        self._moved(x, y, show=False)
        if thing.role in FIELDS:
            before, real = self._front(), self._can(window)
            if real:  # told to take the caret, Safari comes to the front, and the user's letters go into the field
                try:
                    with self._active(window, "a click into a field"):
                        self._send(window, MOVED, x, y)
                        self.sleep(OVER)
                        self._strike(window, x, y, 0, 1)
                except NotOwn:
                    real = False
            if not real:
                self.api.focus(thing)
            end = self.clock() + FOCUS
            self._silent = 0
            while not self.api.focused(thing):
                if self.clock() >= end:
                    if (there := self.api.caret(window.pid)) is None or not there.around(thing):
                        raise (_Refused if real else NotOwn)("the text field at that point doesn't take the caret while its window is behind")
                    self._silent = window.number  # Firefox gives it the caret and names its whole window; what she types is looked for in the field
                    break
                self.sleep(0.02)
            self._caret, self._struck = (window.number, thing), 0
            self._mine(window, before)
            self._keep_front(front, window.pid)
            return
        if not self.api.press(thing if "AXPress" in thing.actions else self._awake(window, x, y)):
            raise _Refused("the thing at that point refused to be pressed without the user's own mouse")
        self._struck = 0
        self._mine(window)
        self._keep_front(front, window.pid)
        if thing.role in MENU_ROLES:
            self._no_menu(window, LIST)

    # ------------------------------------------------------------------ real events
    def _can(self, window: Window) -> bool:
        """Not in the app the user is in: it has one window with the keyboard, and that is theirs."""
        return self.api.real() is not None and window.pid != self.api.active_pid()

    @contextmanager
    def _active(self, window: Window, what: str) -> Iterator[int]:
        """Gives the window that is in front."""
        over = self._activate(window, what)
        try:
            yield over[0].number if over else self._front()
            self.sleep(AFTER)
        finally:
            self._deactivate(window, over)

    def _activate(self, window: Window, what: str) -> list[Window]:
        """The app takes itself for the active one from now on. The windows that lie over this one, the front one first."""
        if self.api.real() is None:
            raise NotOwn(f"{what} {NOT_REAL}")
        if window.pid == self.api.active_pid():
            raise NotOwn(f"the user is in '{window.app}' themselves, and {what} would take the keyboard from the window they are in")
        over = self.api.over(window)
        end = self.clock() + ACTIVE
        said = self.api.real().tell(window.pid, window.number, True)
        while said and not self.api.is_active(window.pid):
            if self.clock() >= end:
                said = False
            self.sleep(0.01)
        if not said:
            self.api.real().tell(window.pid, window.number, False)
            raise NotOwn(f"{what} {NOT_REAL}: '{window.app}' didn't take ALICE's")
        return over

    def _deactivate(self, window: Window, over: list[Window]) -> None:
        self._put_back(window, over)
        if self.api.active_pid() != window.pid:  # else the user has gone there meanwhile
            self.api.real().tell(window.pid, window.number, False)

    def _put_back(self, window: Window, over: list[Window], wait: float = 0.0) -> None:
        """A left press brings its window up. What lay over it goes back, the user's window last."""
        end = self.clock() + wait
        while True:
            now = {w.number for w in self.api.over(window)}
            if any(w.number not in now and self.api.window(w.number) for w in over):
                for w in reversed(over):
                    self.api.lift(w)
                return
            if self.clock() >= end:
                return
            self.sleep(0.005)

    def _send(self, window: Window, kind: int, x: int, y: int, button: int = 0, clicks: int = 0) -> None:
        inside = (x - window.rect[0], y - window.rect[1])
        self.api.real().mouse(window.pid, window.number, kind, (x, y), inside, button, clicks, self._flags())

    def _flags(self) -> int:
        return sum(MODIFIERS[n] for n in self._grip)

    def _strike(self, window: Window, x: int, y: int, button: int, n: int) -> None:
        over = self.api.over(window) if button == 0 else []
        self._send(window, DOWN[button], x, y, button, n)
        try:
            self.sleep(HELD)
        finally:
            self._send(window, UP[button], x, y, button, n)
        if over:
            self._put_back(window, over, UP_COMES)

    def _no_menu(self, window: Window, wait: float = MENU) -> None:
        """A menu takes the user's keyboard as long as it is open. It is closed at once, and said."""
        end = self.clock() + wait
        while not self.api.menu(window.pid):
            if self.clock() >= end:
                return
            self.sleep(0.01)
        if (real := self.api.real()) is not None:
            real.tell(window.pid, window.number, False)  # first: else the user's next letters go into this app once the menu has closed
        for _ in range(5):
            for down in (True, False):
                self.api.key(window.pid, KEYS["escape"], 0, down, "")
            self.sleep(0.05)
            if not self.api.menu(window.pid):
                break
        raise NotOwn("a menu opened there, and it takes the user's keyboard as long as it is open, so it was closed again. ui_act can choose from a list by name")

    def _pressable(self, window: Window, x: int, y: int) -> Thing:
        end = self.clock() + ANSWERS
        while True:
            picture = False
            thing = self.api.thing_at(window.pid, x, y)
            if thing is not None and not thing.holds(x, y):
                thing = None  # beside the point: an answer about the one asked before
            for _ in range(PARENTS):
                if thing is None or thing.role in WHOLE:
                    break
                picture = picture or thing.role in PICTURES and thing.rect is not None and min(thing.rect[2] - thing.rect[0], thing.rect[3] - thing.rect[1]) > ICON
                if thing.role in FIELDS | PRESSES or "AXPress" in thing.actions and not picture:
                    return thing
                thing = self.api.parent(thing)
            if picture:
                break
            if self.clock() >= end:
                break
            self.sleep(0.1)
        if picture:  # Chromium presses a canvas at its corner, whatever the point
            raise NotOwn("a picture or a canvas can be pressed only as a whole there, not at a point in it, without the user's own mouse")
        raise NotOwn("nothing at that point can be pressed without the user's own mouse: macOS sends no click to a window behind")

    def _awake(self, window: Window, x: int, y: int) -> Thing:
        """A button of Chromium's names no press until something asks for all of its accessibility. Pressed before that, it
        answers that all went well and does nothing."""
        self.api.wake(window.pid)
        self._woken.add(window.pid)
        end = self.clock() + WAKES
        while self.clock() < end:
            self.sleep(0.1)
            if "AXPress" in (thing := self._pressable(window, x, y)).actions:
                return thing
        raise NotOwn("the app offers no way to press the thing at that point without the user's own mouse")

    def _keep_front(self, front: int, pid: int) -> None:
        """An app that brings itself to the front because of her press goes back; not when the user went there."""
        if not front or front == pid:
            return
        end = self.clock() + FRONT
        while self.clock() < end:
            if self.api.active_pid() == pid and not self.api.user_pressed(FRONT):
                self.api.activate(front)
                return
            self.sleep(0.02)

    def mouse_down(self, x: int, y: int, button: str = "left") -> None:
        from alice.safety.killswitch import held_tracker

        if self._down is not None:
            self.mouse_up()
        x, y = int(x), int(y)
        self._emergency()
        window = self._window_there(x, y)
        over = self._activate(window, "a drag or a stroke")
        self._down = {"window": window, "over": over, "button": BUTTONS[button], "at": (x, y)}
        held_tracker.register_callback(self.mouse_up)  # double Esc lifts it, whatever this thread is doing
        self._moved(x, y)
        self._send(window, MOVED, x, y)
        self.sleep(OVER)
        self._send(window, DOWN[BUTTONS[button]], x, y, BUTTONS[button], 1)
        self._caret, self._silent, self._struck = None, 0, window.number
        self._mine(window, over[0].number if over else None)
        self._put_back(window, over, UP_COMES)

    def mouse_up(self) -> None:
        from alice.safety.killswitch import held_tracker

        d, self._down = self._down, None
        if d is None:
            return
        held_tracker.unregister_callback(self.mouse_up)
        try:
            self._send(d["window"], UP[d["button"]], *d["at"], d["button"], 1)
            self.sleep(AFTER)
        finally:
            self._deactivate(d["window"], d["over"])

    def scroll(self, delta: int, x: int | None = None, y: int | None = None, sideways: bool = False) -> None:
        """delta: notches, up or to the right."""
        x, y = (int(x), int(y)) if x is not None and y is not None else (self.at or self.api.cursor())
        self._emergency()
        window = self._window_there(x, y)
        with self._active(window, "the wheel"):
            self._moved(x, y, show=False)
            self._send(window, MOVED, x, y)
            self.sleep(OVER)
            step = LINES if delta > 0 else -LINES
            for _ in range(min(NOTCHES, abs(int(delta)))):
                self.api.real().wheel(window.pid, window.number, (x, y), (x - window.rect[0], y - window.rect[1]), 0 if sideways else step,
                                      step if sideways else 0, self._flags())
                self.sleep(PRESS)
        self._worked = window.number

    # ------------------------------------------------------------------ keyboard
    def hold(self, name: str) -> Callable[[], None]:
        from alice.safety.killswitch import held_tracker

        self._grip[name] = self.HOLDS[name]

        def up() -> None:
            held_tracker.unregister_callback(up)
            self._grip.pop(name, None)

        held_tracker.register_callback(up)
        return up

    @staticmethod
    def codes(names: list[str]) -> list[int | None]:
        """1 for a name that is a key, None for one that is none."""
        return [1 if len(n) == 1 or n in KEYS or n in MODIFIERS or n in COMMAND or n in SYSTEM_KEYS else None for n in names]

    def keys(self, names: list[str], vks: list[int], seconds: float | None = None, rest: Callable[[float], Any] | None = None) -> None:
        wanted, said = {*names, *self._grip}, "+".join(names)
        if wanted & SYSTEM_KEYS:
            raise NotOwn(f"{said} is macOS' own, not the app's", system=True)
        if wanted & COMMAND and wanted & {"tab", "space"}:
            raise NotOwn(f"{said} is macOS' own, not the app's", system=True)
        flags = sum({MODIFIERS[n] for n in wanted if n in MODIFIERS}) | (CMD if wanted & COMMAND else 0)
        plain = [n for n in names if n not in MODIFIERS and n not in COMMAND]
        if flags & CTRL and (wanted & ARROWS or "space" in wanted):
            raise NotOwn(f"{said} is macOS' own (Spaces, the input language), not the app's", system=True)
        if len(plain) != 1:
            raise NotOwn(f"ALICE's own keyboard on macOS presses one key at a time, with Shift, Option, Control or Command; {said} is not that")
        window, key = self._field(), plain[0]
        held = seconds is not None and key.lower() in LETTERS  # a letter that is held is a key that is down, not a text
        if len(key) == 1 and not flags & (CTRL | ALT | CMD) and not held:
            self.api.text(window.pid, key.upper() if flags & SHIFT else key)
            return
        if len(key) == 1 and key.lower() not in LETTERS:
            raise NotOwn(f"ALICE's own keyboard on macOS has no {said}")
        if key == "tab" and self._silent:
            self._caret = None  # it has gone on, and nobody says where to
        code = LETTERS[key.lower()] if len(key) == 1 else KEYS[key]
        flags |= FN if key in FAR else 0
        if flags & CMD:
            with self._active(window, said), _hers(*names):  # an app takes Command only while it is active
                self.sleep(OVER)
                self._stroke(lambda down: self.api.real().key(window.pid, window.number, code, flags, down), seconds, rest)
            return
        with _hers(*names):
            self._stroke(lambda down: self.api.key(window.pid, code, flags, down, key if len(key) == 1 else ""), seconds, rest)

    def _stroke(self, send: Callable[[bool], None], seconds: float | None, rest: Callable[[float], Any] | None) -> None:
        send(True)
        try:
            (rest or self.sleep)(PRESS if seconds is None else max(PRESS, seconds))
        finally:
            send(False)

    def text(self, text: str, pace: float = 0.0) -> None:
        """Characters as they are, on any keyboard layout. A new line is Enter."""
        window = self._field()
        caret = self._caret_in(window)
        if self._struck == window.number and (caret is None or self.at is not None and not caret.holds(*self.at)):  # Safari names the field before
            return self._blind(window, text, pace)
        if caret is None:
            raise ToolError(f"nothing in '{window.title or window.app}' has the caret; click the field to type into first")
        rare, before = {c for c in text if ord(c) > 0xFFFF}, self.api.value(caret)
        for done, c in enumerate(text.replace("\r\n", "\n")):
            if done % 24 == 0 and not self.api.alive(window.pid):
                raise ToolError(f"'{window.app}' closed after {done} characters")
            if c in "\n\t":
                for down in (True, False):
                    self.api.key(window.pid, KEYS["enter" if c == "\n" else "tab"], 0, down, "")
            else:
                self.api.text(window.pid, c)
            self.sleep(max(pace, PACE))
        if before is None or not text or "\n" in text or "\t" in text:
            return  # it doesn't say what it holds, or the caret has gone on from there
        end = self.clock() + READS
        while (held := self.api.value(caret)) == before and self.clock() < end:
            self.sleep(0.05)
        if held == before:
            raise ToolError(f"typed, but the field in '{window.app}' says it holds what it held before. Look at the screen before you type it again")
        while held is not None and any(c not in held for c in rare) and self.clock() < end:
            self.sleep(0.05)  # the last of it is still on its way
            held = self.api.value(caret)
        if held is not None and (lost := "".join(sorted(c for c in rare if c not in held))):  # Chromium drops an emoji that comes as a key
            raise ToolError(f"typed, but '{window.app}' took no {lost} from the keyboard; the field has the rest")

    def _blind(self, window: Window, text: str, pace: float) -> None:
        """Into what she clicked for real and Accessibility knows nothing of, such as a page that draws its own text."""
        with self._active(window, "typing there"):
            for c in text.replace("\r\n", "\n"):
                if c in "\n\t":
                    for down in (True, False):
                        self.api.key(window.pid, KEYS["enter" if c == "\n" else "tab"], 0, down, "")
                else:
                    self.api.text(window.pid, c)
                self.sleep(max(pace, PACE))

    def _caret_in(self, window: Window) -> Thing | None:
        """The field with the caret. Safari and Firefox don't tell for a page while its window is behind: there it is the one she clicked."""
        end, silent = self.clock() + CARET, self._silent == window.number
        while True:
            if (thing := self.api.caret(window.pid)) is not None and (not silent or thing.role in FIELDS):
                return thing
            if silent:
                return self._caret[1] if self._caret is not None else None
            if self._caret is not None and self._caret[0] == window.number and self.api.focused(self._caret[1]):
                return self._caret[1]
            if self.clock() >= end:
                break
            self.sleep(0.05)
        # Chromium builds its accessibility anew at times and then answers nothing at all: the field she clicked last still counts
        if self._caret is not None and self._caret[0] == window.number and self.api.focused(self._caret[1]) is None:
            return self._caret[1]
        return None

    def _field(self) -> Window:
        self._emergency()
        window = self.api.window(self.keyboard_window())
        if window is None:
            raise ToolError("no window has the keyboard; click where to type first")
        self._worked = window.number
        return window

    # ------------------------------------------------------------------ for the checks in front of the hand
    def _mine(self, window: Window, front: int | None = None) -> None:
        """front: the window in front before the press, where that may have brought another one up. Asked too late, the user would
        seem to have gone to their own window since, and her next text would go there."""
        self.window = self._worked = window.number
        self._window_since, self._front_then = self.clock(), self._front() if front is None else front

    def _front(self) -> int:
        return w.number if (w := self.api.active()) is not None else 0

    def keyboard_window(self) -> int:
        """The window ALICE types into: the one she clicked last, until the user goes to another one; then the user's. 0: none."""
        front = self.api.active()
        number = front.number if front is not None else 0
        if self.window and self.clock() - self._window_since < STAYS_MINE and number in (self._front_then, self.window) and self.api.window(self.window):
            return self.window
        return number if front is not None and not alices(front.title) else 0

    def types_elsewhere(self) -> bool:
        return self.keyboard_window() != self._front()

    def field(self) -> tuple[str, str]:
        """The field that gets her keys and its role, for the question before something is typed into a password field."""
        window = self.api.window(self.keyboard_window())
        thing = self._caret_in(window) if window is not None else None
        if thing is None:
            return "", ""
        return thing.name, "password" if thing.subrole == "AXSecureTextField" else ""

    def turn_to(self, window: int) -> None:
        if (found := self.api.window(window)) is not None:
            self._mine(found)

    def on_top(self, window: int) -> bool:
        return self.api.window(window) is not None

    def window_now(self) -> tuple[int, ...]:
        return tuple(w for w in (self.window, self._worked) if w)

    def window_at(self, at: tuple[float, float] | None) -> tuple[int, str] | None:
        found = self.api.active() if at is None else self.api.window_at(int(at[0]), int(at[1]))
        return (found.number, found.title) if found is not None else None

    def whose(self, points: list[tuple[int, int]]) -> list[Any]:
        """The windows at these points, or the one her keys go to: for the apps the user keeps from her ([safety])."""
        from alice.safety.privacy import WindowInfo

        found = [self.api.window_at(*p) for p in points] if points else [self.api.window(self.keyboard_window())]
        front = self._front()
        return [WindowInfo(w.title, w.app, None, w.number == front) for w in found if w is not None]

    def users_window(self) -> tuple[int, int, int, int] | None:
        front, mine = self.api.active(), self.api.window(self._worked) if self._worked else None
        return front.rect if front is not None and mine is not None and front.pid != mine.pid else None

    def verdict(self, changed: bool | None) -> None:
        """There is one way here, so nothing is to be learned."""

    @contextmanager
    def quietly(self, window: int) -> Iterator[None]:
        yield


@contextmanager
def _hers(*names: str) -> Iterator[None]:
    """The kill switch hears her Esc as well; two of them are not the user's double Esc."""
    from alice.safety.killswitch import global_kill_switch

    with global_kill_switch.own_esc(list(names)):
        yield


class MacOS:
    """The calls to the system (pyobjc). OSError without the Accessibility permission."""

    WAIT = 1.0  # s an app has to answer an accessibility call

    def __init__(self) -> None:
        if not sys.platform.startswith("darwin"):
            raise OSError("macOS only")
        import AppKit  # type: ignore[import-not-found]
        import ApplicationServices as ax  # type: ignore[import-not-found]
        import Quartz  # type: ignore[import-not-found]

        if not ax.AXIsProcessTrusted():
            raise OSError("ALICE needs the Accessibility permission")
        self.appkit, self.ax, self.q = AppKit, ax, Quartz
        try:
            self._real: RealEvents | None = RealEvents(Quartz)
        except (OSError, AttributeError, ImportError):
            self._real = None  # another macOS: a call has gone

    def real(self) -> RealEvents | None:
        return self._real

    # -- the user's
    def cursor(self) -> tuple[int, int]:
        p = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
        return int(p.x), int(p.y)

    def corners(self) -> list[tuple[int, int]]:
        _err, ids, count = self.q.CGGetActiveDisplayList(16, None, None)
        out = []
        for d in list(ids or [])[:count]:
            b = self.q.CGDisplayBounds(d)
            left, top = int(b.origin.x), int(b.origin.y)
            right, bottom = left + int(b.size.width) - 1, top + int(b.size.height) - 1
            out += [(left, top), (right, top), (left, bottom), (right, bottom)]
        return out

    def active_pid(self) -> int:
        """Of the app in front. NSWorkspace hears of a change only in a thread with a run loop; the list of windows knows at once."""
        return front.pid if (front := next(iter(self._windows()), None)) is not None else 0

    def activate(self, pid: int) -> None:
        app = self.appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            app.activateWithOptions_(0)

    def user_pressed(self, seconds: float) -> bool:
        """Has the user pressed a mouse button in these last seconds? What ALICE posts to a process isn't counted there."""
        return self.q.CGEventSourceSecondsSinceLastEventType(self.q.kCGEventSourceStateHIDSystemState, self.q.kCGEventLeftMouseDown) < seconds

    def alive(self, pid: int) -> bool:
        app = self.appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return app is not None and not app.isTerminated()

    # -- windows, the front one first
    def _windows(self) -> list[Window]:
        q, out = self.q, []
        rows = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements, q.kCGNullWindowID)
        for w in rows or []:
            if w.get("kCGWindowLayer", 0) != 0 or w.get("kCGWindowAlpha", 1) == 0:
                continue  # the menu bar, the Dock, a window nobody sees
            b = w["kCGWindowBounds"]
            left, top = int(b["X"]), int(b["Y"])
            app = str(w.get("kCGWindowOwnerName") or "")
            out.append(Window(int(w["kCGWindowNumber"]), int(w["kCGWindowOwnerPID"]), str(w.get("kCGWindowName") or app),
                              (left, top, left + int(b["Width"]), top + int(b["Height"])), app))
        return out

    def window(self, number: int) -> Window | None:
        return next((w for w in self._windows() if w.number == number), None) if number else None

    def window_at(self, x: int, y: int) -> Window | None:
        return next((w for w in self._windows() if w.rect[0] <= x < w.rect[2] and w.rect[1] <= y < w.rect[3]), None)

    def active(self) -> Window | None:
        return next(iter(self._windows()), None)

    def over(self, window: Window) -> list[Window]:
        """What lies over it, the front one first: the window in front, and those that cover a part of it."""
        out = []
        for w in self._windows():
            if w.number == window.number:
                return out
            a, b = w.rect, window.rect
            if not out or a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                out.append(w)
        return []

    def lift(self, window: Window) -> None:
        """This window over all others. Its app does not become the active one by that."""
        for ref in self._get(self._app(window.pid), "AXWindows") or ():
            if self._rect(ref) is not None and all(abs(a - b) <= 1 for a, b in zip(self._rect(ref) or (), window.rect)):
                self.ax.AXUIElementPerformAction(ref, "AXRaise")
                return

    def is_active(self, pid: int) -> bool:
        return bool(self._get(self._app(pid), "AXFrontmost"))

    def menu(self, pid: int) -> bool:
        """Has it a menu open?"""
        q = self.q
        rows = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly, q.kCGNullWindowID)
        return any(int(w["kCGWindowOwnerPID"]) == pid and int(w.get("kCGWindowLayer", 0)) == q.CGWindowLevelForKey(q.kCGPopUpMenuWindowLevelKey) for w in rows or [])

    # -- accessibility
    def _get(self, ref: Any, what: str) -> Any:
        err, value = self.ax.AXUIElementCopyAttributeValue(ref, what, None)
        return None if err else value

    def _thing(self, ref: Any) -> Thing | None:
        if ref is None:
            return None
        err, names = self.ax.AXUIElementCopyActionNames(ref, None)
        return Thing(ref, str(self._get(ref, "AXRole") or ""), str(self._get(ref, "AXSubrole") or ""),
                     str(self._get(ref, "AXTitle") or self._get(ref, "AXDescription") or ""), frozenset(names or ()) if not err else frozenset(),
                     self._rect(ref))

    def _rect(self, ref: Any) -> tuple[int, int, int, int] | None:
        at, size = self._get(ref, "AXPosition"), self._get(ref, "AXSize")
        if at is None or size is None:
            return None
        ok, p = self.ax.AXValueGetValue(at, self.ax.kAXValueCGPointType, None)
        good, s = self.ax.AXValueGetValue(size, self.ax.kAXValueCGSizeType, None)
        return (int(p.x), int(p.y), int(p.x + s.width) + 1, int(p.y + s.height) + 1) if ok and good else None

    def _app(self, pid: int) -> Any:
        app = self.ax.AXUIElementCreateApplication(pid)
        self.ax.AXUIElementSetMessagingTimeout(app, self.WAIT)
        return app

    def thing_at(self, pid: int, x: int, y: int) -> Thing | None:
        err, ref = self.ax.AXUIElementCopyElementAtPosition(self._app(pid), float(x), float(y), None)
        if err or ref is None:  # a page of Safari belongs to a process of its own; this window is the top one there (window_at)
            err, ref = self.ax.AXUIElementCopyElementAtPosition(self.ax.AXUIElementCreateSystemWide(), float(x), float(y), None)
        return None if err else self._thing(ref)

    def parent(self, thing: Thing) -> Thing | None:
        return self._thing(self._get(thing.ref, "AXParent"))

    def caret(self, pid: int) -> Thing | None:
        return self._thing(self._get(self._app(pid), "AXFocusedUIElement"))

    def value(self, thing: Thing) -> str | None:
        """What a field holds. None: it doesn't say, or it is a password."""
        value = self._get(thing.ref, "AXValue") if thing.subrole != "AXSecureTextField" else None
        return str(value) if value is not None else None

    def focus(self, thing: Thing) -> None:
        self.ax.AXUIElementSetAttributeValue(thing.ref, "AXFocused", True)

    def focused(self, thing: Thing) -> bool | None:
        """None: no answer."""
        value = self._get(thing.ref, "AXFocused")
        return None if value is None else bool(value)

    def press(self, thing: Thing) -> bool:
        return self.ax.AXUIElementPerformAction(thing.ref, "AXPress") == 0

    def wake(self, pid: int, on: bool = True) -> None:
        """All of a Chromium app's accessibility, on or off again: Electron's own attribute for it, Chrome's where that isn't known."""
        app = self._app(pid)
        if self.ax.AXUIElementSetAttributeValue(app, "AXManualAccessibility", on):
            self.ax.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", on)

    # -- keys, to one process
    def key(self, pid: int, code: int, flags: int, down: bool, char: str) -> None:
        event = self.q.CGEventCreateKeyboardEvent(None, code, down)
        if char:
            self.q.CGEventKeyboardSetUnicodeString(event, len(char), char)
        self.q.CGEventSetFlags(event, flags)
        self.q.CGEventPostToPid(pid, event)

    def text(self, pid: int, char: str) -> None:
        units = len(char.encode("utf-16-le")) // 2
        for down in (True, False):
            event = self.q.CGEventCreateKeyboardEvent(None, 0, down)
            self.q.CGEventKeyboardSetUnicodeString(event, units, char)
            self.q.CGEventSetFlags(event, 0)  # no modifier that the user happens to hold
            self.q.CGEventPostToPid(pid, event)
