"""ALICE's own hand: one mouse and one keyboard that are not the user's. How it works: alice/modes/own/__init__.py.

`mouse_down`, `move`, `mouse_up`, `click`, `scroll`, `keys` and `text` do one input each, at once and in the thread that asks.
What can't be done this way raises `NotOwn` before the app has got anything of it (a drag that turns out to be the system's
drag and drop is taken back first).
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from alice.modes.own import LetGo, NotOwn
from alice.modes.own import api as w
from alice.tools.base import ToolError

MESSAGE, TOUCH, ELEMENT, REAL = "message", "touch", "element", "real"
# Kinds of windows (not apps) whose toolkit reads the pointer from the system: a posted mouse message is thrown away.
WINUI = ("Microsoft.UI.Content.", "Windows.UI.Core.CoreWindow", "Windows.UI.Composition.DesktopWindowContentBridge", "Windows.UI.Input.InputSite",
         "ApplicationFrameWindow", "WinUIDesktopWin32WindowClass")
WPF = ("HwndWrapper[",)
MENU = "#32768"  # Windows' own menus ask where the pointer was when a message was sent, and that is the user's
TK = ("TkTopLevel", "TkChild")  # takes a click from a message, but asks the system where the pointer is when it moves
OLE_DRAG = "CLIPBRDWNDCLASS"  # the window that has the mouse while the system carries something from one place to another
BUTTONS = {"left": (0x01, 0x0201, 0x0202, 0x0203, 0x0001), "right": (0x02, 0x0204, 0x0205, 0x0206, 0x0002),
           "middle": (0x04, 0x0207, 0x0208, 0x0209, 0x0010)}  # its key, down, up, double, MK_
MODIFIERS = {0x10: (0x10, 0xA0), 0x11: (0x11, 0xA2), 0x12: (0x12, 0xA4)}  # shift, ctrl, alt: with the left one of the two
SYSTEM_KEYS = frozenset({"win", "winleft", "winright", "command", "printscreen", "prtsc", "prtscr", "prntscrn", "capslock", "numlock", "scrolllock",
                         "volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack", "stop", "sleep"})
SYSTEM_COMBOS = (frozenset({"alt", "tab"}), frozenset({"alt", "escape"}), frozenset({"ctrl", "escape"}), frozenset({"ctrl", "shift", "escape"}))
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}
BESIDE = -9  # px from the corner of a window, outside it: a button let go there is not pressed
PRESS = 0.02  # s a button is down in a click: the app has to look at it while it is
OVER = 0.005  # s between coming over a thing and pressing it
KEPT_BACK = 0.25  # s after an input its window is still kept from coming to the front: some do when the finger has gone
ALIVE = 0.03  # s between two signs of a finger that rests: Windows lifts one it hears nothing of
CLOSES = 0.3  # s an app keeps the mouse to itself after a real input before that is taken for an open menu
CAME = 1.0  # s after an input in which her window in front is taken for its doing
PACE = 0.003  # s for a character
SETTLED = 0.03  # s an app gets for what it still had of the user's pointer, before a line begins under it
TOUCHED = 0.3  # s after a finger in which an app may still hear of it: Ctrl+A typed an "a", and after Tab the field had the keyboard back
PROMOTED = 0.2  # s after a finger in which a pressed mouse button may be what Windows made of it, not the user's
COMES = 0.4  # s her window has to come to the front for the real keyboard
GIVE_BACK = 0.08  # s an app has to take a real input before the user's window is in front again
WATCH_FRONT = 0.5  # s after an input in which an app that comes to the front by itself is sent back
MISSES = 2  # times in a row that a way showed nothing before the next one is tried: once may be a click on nothing
FORGOTTEN = 120.0  # s after which an app that took nothing is tried again
STAYS_MINE = 60.0  # s the window ALICE clicked last has her keyboard
REPEAT_AFTER, REPEAT = 0.4, 0.033  # s: a held key, as a keyboard repeats it
SHOWN_EVERY = 0.04  # s between two places of the pointer on the HUD


class Hand:
    HOLDS = {"shift": 0x10, "ctrl": 0x11, "alt": 0x12}  # what she can keep down while she does something else

    def __init__(self, api: Any, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 elements: Any = None, show: Callable[[int, int], Any] | None = None):
        self.api, self.clock, self.sleep = api, clock, sleep
        if elements is None:
            from alice.modes.own import elements
        self.elements = elements
        self.show = show or _show
        self.borrow: Callable[[], Any] | None = None
        self.pointer: Any = None  # pyautogui as this hand (alice/modes/own/pointer.py)
        self.at: tuple[int, int] | None = None  # where ALICE's pointer is
        self.window = 0  # the top window of her last click: her keyboard goes there
        self._below = 0  # the one a menu or a list opened from, while she works in that
        self._window_since = 0.0
        self._front_then = 0  # the user's window at that moment
        self.whole = False  # a stroke is under way that the real mouse would do again from the start (own.stroke)
        self._worked = 0  # the top window of her last input, mouse or keyboard
        self._kept: dict[int, Any] = {}  # windows kept from coming to the front -> (how it ends, when)
        self._grip: dict[str, int] = {}  # keys that stay down through the inputs that come (alice/tools/held.py)
        self._told: dict[str, int] = {}  # which of them an app has heard of -> its window
        self._users: tuple[int, set[int], float, int] = (0, set(), 0.0, 0)  # the user's window, the processes she touched, when, which window
        self._down: dict[str, Any] | None = None  # a press that hasn't ended
        self._misses: dict[tuple[str, str], tuple[int, float]] = {}  # (kind of window, kind of input) -> inputs that showed nothing, when
        self._proven: set[tuple[str, str]] = set()
        self._sent: list[tuple[str, str]] = []  # since the last verdict
        self.stands: Callable[[], bool] | None = None  # while the button of a click is down: is what it went down on still there?
        self.slides = False  # it has just been seen to slide
        self.many = False  # others look like it: the button that every row has
        self._corner = True  # a pointer that already rests in a corner is no emergency stop
        self._shown = 0.0
        self._lifted = -1.0  # when her finger went up
        self._keyed = False  # a key since the last click: the cursor or a selection may be anywhere, also in another field
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ which way
    def ways(self, hwnd: int, what: str) -> tuple[str, ...]:
        kinds = (self.api.cls(hwnd), self.api.cls(self.api.root(hwnd)))
        if MENU in kinds:
            return {"click": (ELEMENT, TOUCH), "keys": (MESSAGE,)}.get(what, ())
        if any(k.startswith(WPF) for k in kinds):
            return {"click": (ELEMENT, TOUCH), "scroll": (ELEMENT,), "text": (ELEMENT, MESSAGE), "keys": (MESSAGE,)}.get(what, ())
        if any(k.startswith(TK) for k in kinds):
            return () if what == "press" else (MESSAGE,)
        if any(k.startswith(WINUI) for k in kinds) and not self._classic(hwnd):
            return {"click": (TOUCH, ELEMENT), "press": (TOUCH,), "scroll": (ELEMENT,), "text": (ELEMENT, MESSAGE)}.get(what, (MESSAGE,))
        return (MESSAGE,)

    def _classic(self, hwnd: int) -> bool:
        """A WinUI window can hold a classic control (the text of the Windows 11 Notepad): that one takes messages."""
        return self.api.root(hwnd) != hwnd and not self.api.cls(hwnd).startswith(WINUI)

    def _way(self, hwnd: int, what: str) -> str:
        """The way to try now. NotOwn when none is left for this kind of window."""
        key = (self._app(hwnd), what)
        missed, when = self._misses.get(key, (0, 0.0))
        if missed and self.clock() - when > FORGOTTEN:
            del self._misses[key]
            missed = 0
        ways, n = self.ways(hwnd, what), missed // MISSES
        if self.borrow is not None and self._takes_the_device(hwnd, key):
            raise NotOwn("this app has the whole screen or holds the mouse, and reads the real mouse and keyboard")
        if ways and self.borrow is None:
            n %= len(ways)  # Background mode has nothing else: the answer says each time that nothing was seen
        if n >= len(ways):
            why = "this app takes no such input from ALICE's own mouse and keyboard" if not ways else \
                "this app showed nothing after input from ALICE's own mouse and keyboard"
            raise NotOwn(why)
        self._sent.append(key)
        return ways[n]

    def _takes_the_device(self, hwnd: int, key: tuple[str, str]) -> bool:
        """A game: in front, and it keeps the pointer inside its window, or it covers the screen and has never answered to
        ALICE's own input. It asks the devices themselves, so a message would do nothing, or half of it. The user isn't
        working in another window then."""
        root = self.api.root(hwnd) or hwnd
        if root != self.api.foreground():
            return False
        return self.api.confines(root) or (key not in self._proven and self.api.covers_screen(root))

    def on_top(self, hwnd: int) -> bool:
        """Is this window seen where it stands, and not behind another one?"""
        left, top, right, bottom = self.api.rect(hwnd)
        return self.api.root(self.api.window_at((left + right) // 2, (top + bottom) // 2)) == hwnd

    def _app(self, hwnd: int) -> str:
        return f"{self.api.pid(hwnd)}:{self.api.cls(hwnd)}"

    def verdict(self, changed: bool | None) -> None:
        """What the screen showed after the inputs since the last verdict. An app that has shown an effect of this kind of
        input before takes it: then nothing was there to press."""
        sent, self._sent = set(self._sent), []
        if changed:
            self._proven |= sent
            for key in sent:
                self._misses.pop(key, None)
        elif changed is False:
            if any(what == "click" for _app, what in sent) and self._half_hidden(self.window):
                # A person clicks there to have it in front. She gets to see it, the keyboard stays where the user is
                self.api.raise_quietly(self.window)
                return
            for key in sent - self._proven:
                self._misses[key] = (self._misses.get(key, (0, 0.0))[0] + 1, self.clock())

    def _half_hidden(self, root: int) -> bool:
        """Does the user's window lie over part of this one?"""
        front = self.api.foreground()
        if not root or not front or front == root or not self.api.alive(root) or not self.api.alive(front):
            return False
        (a, b, c, d), (e, f, g, h) = self.api.rect(root), self.api.rect(front)
        return a < g and e < c and b < h and f < d and root not in self.api.above(front)

    # ------------------------------------------------------------------ before each input
    def _window(self, x: int, y: int) -> int:
        self._emergency()
        hwnd = self.api.window_at(x, y)
        if not hwnd:
            raise NotOwn("there is no window at that point")
        if self.api.hung(self.api.root(hwnd)):
            raise ToolError(f"'{self.api.title(self.api.root(hwnd))}' does not respond; nothing was sent. Wait, then look again.")
        return hwnd

    def _emergency(self) -> None:
        """The user's pointer pushed into a corner of the screen stops ALICE, on this way too."""
        x, y = self.api.cursor()
        there = any(abs(x - cx) <= 1 and abs(y - cy) <= 1 for cx, cy in self.api.corners())
        if there and not self._corner:
            self._corner = True
            from alice.tools.computer import _pyautogui

            with _real():
                raise _pyautogui().FailSafeException("the mouse is in a corner of the screen")
        self._corner = there

    def _post(self, hwnd: int, msg: int, wparam: int, lparam: int, may_go: bool = False, held: tuple[tuple[int, ...], bool] | None = None) -> None:
        """may_go: the window may be gone by now, because of the press right before: a menu, a message with an OK.
        held: what counts as down (True) or no longer (False) from this message on."""
        if not self.api.post(hwnd, msg, wparam, lparam, held) and not (may_go and not self.api.alive(hwnd)):
            if self.stands is not None and not self.api.alive(hwnd) and self.api.alive(self.api.root(self.api.window_at(*(self.at or (0, 0))))):
                raise LetGo  # a button of a list that was drawn anew this very moment
            raise ToolError(f"Windows let no input of ALICE's reach '{self.api.title(self.api.root(hwnd))}': it runs as administrator, or it has "
                            "just been closed. Nothing was done; tell the user.")

    def _mine(self, hwnd: int) -> None:
        root = self.api.root(hwnd)
        if not self.api.alive(root) and self.api.alive(self.window):
            root = self.window  # what she pressed has closed: a line of a menu
        elif self.window and root != self.window and self.api.pid(root) == self.api.pid(self.window):
            self._below = self.window  # a menu, a list that dropped down: the keyboard is back there when that is gone
        self.window, self._window_since, self._front_then = root, self.clock(), self._front()
        self._worked = self.window

    def _moved(self, x: int, y: int, show: bool = True) -> None:
        """show: false for a click, whose place the HUD shows already (views.Aim)."""
        self.at = (int(x), int(y))
        if show and self.clock() - self._shown >= SHOWN_EVERY:
            self._shown = self.clock()
            self.show(int(x), int(y))

    # ------------------------------------------------------------------ the front stays the user's
    @contextmanager
    def _behind(self, root: int) -> Iterator[None]:
        """An input in this window doesn't bring it to the front, nor does what the app makes of it right after."""
        self._hold_back(root)
        try:
            yield
        finally:
            self._let_front(root)

    def _hold_back(self, root: int) -> None:
        with self._lock:
            kept = self._kept.get(root)
            if kept is None:
                kept = self._kept[root] = [self.api.not_to_front(root), None]
                kept[0].__enter__()
            elif kept[1] is not None:
                kept[1].cancel()
            kept[1] = None

    def _let_front(self, root: int) -> None:
        def over(timer: Any) -> None:
            with self._lock:
                kept = self._kept.get(root)
                if kept is None or kept[1] is not timer:
                    return
                del self._kept[root]
            kept[0].__exit__(None, None, None)

        with self._lock:
            if (kept := self._kept.get(root)) is None:
                return
            kept[1] = timer = threading.Timer(KEPT_BACK, lambda: over(timer))
            timer.daemon = True
        timer.start()

    def free(self) -> None:
        """Every window as it was (at the end of ALICE)."""
        with self._lock:
            kept, self._kept = list(self._kept.values()), {}
        for how, timer in kept:
            if timer is not None:
                timer.cancel()
            how.__exit__(None, None, None)

    @contextmanager
    def lent(self, keyboard: bool) -> Iterator[None]:
        """Round one input of the real mouse or keyboard. The user, who was in another window, has it and their pointer back after it."""
        front, at = self._front(), self.api.cursor()
        above = self.api.above(front) if front else set()
        there = self.keyboard_window() if keyboard else 0
        if there and there != front:
            self._to_the_front(there)
        yield
        now = self.api.foreground()
        if not front or now == front or not self.api.alive(front):
            return
        self.sleep(GIVE_BACK)
        self._worked = now
        end = self.clock() + CLOSES
        while self.api.gui(now)[1] or self.api.user_presses():
            if self.clock() > end:
                return  # a menu is open there, which would close
            self.sleep(0.01)
        self.api.put_cursor(*at)
        self.api.bring_back(front)
        if now in above:  # the two lay the other way round before: hers would be gone from the screen
            self.api.raise_quietly(now)

    def _to_the_front(self, there: int) -> None:
        """Her window for the real keyboard. Right after a click of hers it is still kept back, and Windows gave the keys to nobody."""
        with self._lock:
            kept = self._kept.pop(there, None)
        if kept is not None:
            if kept[1] is not None:
                kept[1].cancel()
            kept[0].__exit__(None, None, None)
        end = self.clock() + COMES
        while True:
            self.api.bring_back(there)
            if self.api.foreground() == there and self.api.gui(there)[0]:
                return
            if self.clock() > end:
                break
            self.sleep(0.02)
        if self.api.foreground() != there:
            raise ToolError(f"'{self.api.title(there)}' did not come to the front, so no key was sent. Click in it with hands, then try again.")

    def _front(self) -> int:
        """The window the user is in. Not the one that has come to the front a moment ago because ALICE touched it: that one
        goes back."""
        now = self.api.foreground()
        users, pids, when, touched = self._users
        if users and now != users and self.clock() - when < CAME and self.api.pid(now) in pids and self.api.alive(users):
            self._give_back(users, now, touched)
            return users
        return now

    def _give_back(self, users: int, hers: int, touched: int) -> None:
        """The keyboard to the user's window again. Hers goes behind it, but not one that has only now opened, which she has to
        see, nor one that lay before the user's all along, as she could not have pressed there otherwise."""
        x, y = self.at or (0, 0)
        left, top, right, bottom = self.api.rect(users)
        shown = hers != touched or left <= x < right and top <= y < bottom
        self.api.bring_back(users)
        if shown:
            self.api.raise_quietly(hers)

    def _keep_front(self, front: int, hwnd: int) -> None:
        """An app that comes to the front because ALICE touched it goes back behind the user's window. Not a window that opens
        in the user's own app, and not when the user's own hand is on the mouse."""
        pids = {self.api.pid(hwnd), self.api.pid(self.api.root(hwnd))}  # a frame of the system's round a Store app is another process
        if not front or self.api.pid(front) in pids or front != self.api.foreground() and self.api.pid(self.api.foreground()) not in pids:
            return

        self._users = (front, pids, self.clock(), self.api.root(hwnd))

        def look() -> bool:
            now = self.api.foreground()
            if now and now != front and self.api.pid(now) in pids and self.api.alive(front):
                if self.clock() - self._lifted > PROMOTED and self.api.user_presses() \
                        and self.api.root(self.api.window_at(*self.api.cursor())) in (now, self.api.root(hwnd)):
                    self._users = (0, set(), 0.0, 0)
                    return False  # the user went there
                self._give_back(front, now, self.api.root(hwnd))
            return True

        def watch() -> None:
            end = time.monotonic() + WATCH_FRONT
            while time.monotonic() < end and look():
                time.sleep(0.002)

        if look():
            threading.Thread(target=watch, name="alice-front", daemon=True).start()

    # ------------------------------------------------------------------ keys that stay down
    def hold(self, name: str) -> Callable[[], None]:
        """Shift, Ctrl or Alt down until what comes back is called. It counts as held for the apps she clicks in, at each input;
        the user's own typing in another window doesn't get it."""
        from alice.safety.killswitch import held_tracker

        self._grip[name] = self.HOLDS[name]

        def up() -> None:
            held_tracker.unregister_callback(up)
            self._grip.pop(name, None)
            if hwnd := self._told.pop(name, 0):
                vk = self.HOLDS[name]
                self.api.post(hwnd, w.WM_KEYUP, vk, 0xC0000001 | self.api.scan(vk) << 16)

        held_tracker.register_callback(up)
        return up

    def held_now(self) -> list[str]:
        return list(self._grip)

    def _count(self, vks: tuple[int, ...], down: bool) -> None:
        self.api.held(self._with_grip(*vks), down)

    def _with_grip(self, *vks: int) -> tuple[int, ...]:
        return (*vks, *(k for vk in self._grip.values() for k in MODIFIERS[vk]))

    @staticmethod
    def _up(shared: bool, vk: int) -> tuple[tuple[int, ...], bool] | None:
        """The button no longer counts as held, what she holds on the keyboard does. As with a real one before the app takes the
        "up": some ask for the button itself and would miss that it went (Tk opened no menu under the right one)."""
        return ((vk,), False) if shared else None

    def _tell(self, hwnd: int) -> None:
        """The app hears of a held key as of any other, once, in the window where she works. Not of Alt: that opens the menu."""
        for name, vk in self._grip.items():
            if name not in self._told and name != "alt":
                self._told[name] = self.api.gui(hwnd)[0] or hwnd
                self._post(self._told[name], w.WM_KEYDOWN, vk, 1 | self.api.scan(vk) << 16)

    def _mk(self) -> int:
        """Shift and Ctrl as a mouse message tells of them."""
        return (4 if "shift" in self._grip else 0) | (8 if "ctrl" in self._grip else 0)

    def _no_grip(self) -> None:
        if self._grip:
            self._sent.pop()
            raise NotOwn(f"this app doesn't see {'+'.join(self._grip)} held on ALICE's own keyboard")

    # ------------------------------------------------------------------ mouse
    def move(self, x: int, y: int) -> None:
        x, y = int(x), int(y)
        d = self._down
        if d is None:
            hwnd = self._window(x, y)
            if MESSAGE in self.ways(hwnd, "press"):
                self._post(hwnd, w.WM_MOUSEMOVE, 0, _pack(*self.api.client(hwnd, x, y)))
        elif d["way"] == TOUCH:
            d["at"] = (x, y)
            self._finger(d, w.INRANGE | w.INCONTACT | w.FIRST | w.UPDATE)
        else:
            d["at"] = (x, y)
            self._post(d["hwnd"], w.WM_MOUSEMOVE, d["mk"], _pack(*self.api.client(d["hwnd"], x, y)))
            self._system_drag(d)
        self._moved(x, y)

    def mouse_down(self, x: int, y: int, button: str = "left") -> None:
        if self._down is not None:
            self.mouse_up()
        x, y = int(x), int(y)
        hwnd = self._window(x, y)
        way = self._way(hwnd, "press")
        vk, down, _up, _double, mk = BUTTONS[button]
        front = self._front()
        d: dict[str, Any] = {"hwnd": hwnd, "way": way, "button": button, "mk": mk, "vk": vk, "at": (x, y), "front": front, "shared": False}
        self._moved(x, y)
        if way == TOUCH:
            self._no_grip()
            if button != "left":
                self._sent.pop()
                raise NotOwn(f"a held {button} button has no finger")
            self._down = d
            self._touch_down(d)
        else:
            d["mk"] = mk = mk | self._mk()
            self._down = d
            root, on_top = self.api.root(hwnd), self.api.stays_on_top(self.api.root(hwnd))
            both = self.api.root(self.api.window_at(*self.api.cursor())) == root
            if both and on_top:  # as it is pressed it raises itself over the shield too
                self._down = None
                raise NotOwn("the user's pointer lies on this window as well, and the window keeps itself on top of everything")
            try:
                self.api.shield(root, x, y)
                self._post(hwnd, w.WM_MOUSEMOVE, self._mk(), _pack(*self.api.client(hwnd, x, y)))
                if both:
                    self.api.caught_up(hwnd)  # what it had heard of the user's pointer before the shield was there
                    self.sleep(SETTLED)
                self.sleep(OVER)
                d["shared"] = self.api.share(hwnd, True)
                if d["shared"]:
                    self._count((), True)
                    self._tell(hwnd)
                # Once more: a button that saw the user's pointer leave as the shield came would forget the press
                self._post(hwnd, w.WM_MOUSEMOVE, self._mk(), _pack(*self.api.client(hwnd, x, y)),
                           held=(self._with_grip(vk), True) if d["shared"] else None)
                self._post(hwnd, down, mk, _pack(*self.api.client(hwnd, x, y)))
                if on_top:
                    self.api.caught_up(hwnd)
                    self.api.shield(root, x, y)  # over it again, in case the user's pointer comes by
            except BaseException:  # the window has gone meanwhile: nobody lets go of a button that never went down
                self._down = None
                self.api.shield(0)
                if d.get("shared"):
                    self._count((vk,), False)
                    self.api.share(hwnd, False)
                raise
        from alice.safety.killswitch import held_tracker

        held_tracker.register_callback(self.let_go)  # double Esc lifts it, whatever this thread is doing
        self._mine(hwnd)

    def mouse_up(self) -> None:
        from alice.safety.killswitch import held_tracker

        d, self._down = self._down, None
        if d is None:
            return
        held_tracker.unregister_callback(self.let_go)
        try:
            if d.get("lifted"):
                return
            if d["way"] == TOUCH:
                self._touch_up(d)
            else:
                self.api.caught_up(d["hwnd"])
                self._system_drag(d)
                self._post(d["hwnd"], BUTTONS[d["button"]][2], 0, _pack(*self.api.client(d["hwnd"], *d["at"])), held=self._up(d["shared"], d["vk"]))
                self.api.caught_up(d["hwnd"])
        finally:
            d["over"] = True
            if d["way"] == MESSAGE:
                self.api.shield(0)
            if d["shared"]:
                self._count((d["vk"],), False)
                self.api.share(d["hwnd"], False)
        self._keep_front(d["front"], d["hwnd"])

    def let_go(self) -> None:
        """An abort, from any thread: what is down goes up now. The thread that pressed it tidies up after itself."""
        d = self._down
        if d is None or d.get("lifted"):
            return
        d["lifted"] = True
        try:
            if d["way"] == TOUCH:
                self._touch_up(d)
            else:
                self._post(d["hwnd"], BUTTONS[d["button"]][2], 0, _pack(*self.api.client(d["hwnd"], *d["at"])))
        except (OSError, ToolError):
            pass  # the window has gone, and the button with it

    def _system_drag(self, d: dict[str, Any]) -> None:
        """The system has begun to carry something. It follows the user's pointer, not ALICE's, and would drop it there: taken
        back with Esc while the button still counts as held."""
        _focus, capture = self.api.gui(d["hwnd"])
        if not capture or self.api.cls(capture).upper() != OLE_DRAG:
            return
        end = self.clock() + 0.5
        while capture and self.api.cls(capture).upper() == OLE_DRAG and self.clock() < end:
            self.api.post(capture, w.WM_KEYDOWN, 0x1B, 1)
            self.sleep(0.01)
            _focus, capture = self.api.gui(d["hwnd"])
        d["lifted"] = True
        raise NotOwn("Windows carries this from one place to another with its one pointer, the user's")

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, interval: float = 0.0) -> None:
        x, y = int(x), int(y)
        if clicks <= 0:
            return self.move(x, y)
        hwnd = self._window(x, y)
        front, way = self._front(), self._way(hwnd, "click")
        self._keyed = False
        self._moved(x, y, show=False)
        if way != MESSAGE:
            self._no_grip()
        if way == ELEMENT:
            with self._behind(self.api.root(hwnd)):
                done = clicks == 1 and button == "left" and self.elements.press(x, y)
                if not done and clicks == 1 and button == "left":
                    took = self.elements.focus(x, y, lambda: self._wake(self.api.root(hwnd)))
                    if took is not False:
                        self._keep_front(front, hwnd)  # some fields have the keyboard only if their window was in front for a moment
                    done = bool(took)
            if not done:  # it offers nothing to press (a picture, a field that can't say where its cursor is): a finger, now
                way = TOUCH
        if way == TOUCH:
            self._lifted = self.clock()
            self._keep_front(front, hwnd)
            if button == "middle":
                self._sent.pop()
                raise NotOwn("this app takes no middle button from ALICE's own mouse")
            for n in range(clicks):
                if n:
                    self.sleep(max(interval, 0.05))
                d = {"hwnd": hwnd, "way": TOUCH, "button": button, "at": (x, y), "kind": w.PT_PEN if button == "right" else w.PT_TOUCH}
                self._touch_down(d)
                self.sleep(PRESS)
                self._touch_up(d)
        elif way == MESSAGE:
            vk, down, up, double, mk = BUTTONS[button]
            at, mk = _pack(*self.api.client(hwnd, x, y)), mk | self._mk()
            # With the user's pointer over the same window, down and up go out as one: an app takes posted messages before it looks
            # where the real pointer has gone, and a button that saw that one leave would forget the press.
            root = self.api.root(hwnd)
            users = self.api.root(self.api.window_at(*self.api.cursor())) == root
            # Two such clicks are none too: a browser counts no press that went up in the same millisecond. And Tk asks the system
            # whether a button is down whenever it hears of a pointer, so when it hears of the user's just then, the press is
            # taken for one at that place, on the empty part of the window. So the user's pointer is kept out for a moment, as it
            # is while a line is drawn (mouse_down). Not for every click: what shows only under that pointer would go away.
            stands = self.stands if clicks == 1 and button == "left" else None
            covered = users and (clicks > 1 or stands is not None and self.slides or any(self.api.cls(h).startswith(TK) for h in (hwnd, root)))
            pinned = covered and self.api.stays_on_top(root)  # it raises itself over the shield as it is pressed
            if pinned and clicks > 1:
                self._sent.pop()
                raise NotOwn("the user's pointer lies on this window as well, and the window keeps itself on top of everything")
            # A browser goes by the messages alone, so there the button can be down for a moment without any of this. It hears of the
            # user's pointer meanwhile, and a map takes that for a drag: so only where a slide could put another of its kind there
            held = stands is not None and self.many and self.api.cls(hwnd).startswith("Chrome_")
            gone = False
            try:  # from here on: a sheet that stays where it is would keep the user's own clicks from this window
                if covered:
                    self.api.shield(root, x, y)
                    users = False
                self._post(hwnd, w.WM_MOUSEMOVE, self._mk(), at)
                if covered:
                    self.api.caught_up(hwnd)
                    self.sleep(SETTLED)
                    self._post(hwnd, w.WM_MOUSEMOVE, self._mk(), at)
                if not users or held:
                    self.sleep(OVER)
                for n in range(clicks):
                    if n and interval > PRESS:
                        self.sleep(interval - PRESS)
                    shared = self.api.share(hwnd, True)
                    try:
                        if shared:
                            self._count((), True)
                            self._tell(hwnd)
                        held_now = (self._with_grip(vk), True) if shared else None
                        if users:
                            self._post(hwnd, w.WM_MOUSEMOVE, self._mk(), at, held=held_now)
                            held_now = None
                        self._post(hwnd, double if n % 2 else down, mk, at, held=held_now)
                        if pinned:
                            self.api.caught_up(hwnd)
                            self.api.shield(root, x, y)  # in front of it again
                        rests = not users or held
                        if rests:
                            self.sleep(PRESS)
                            self.api.caught_up(hwnd)
                            if gone := stands is not None and not stands():
                                at = _pack(BESIDE, BESIDE)
                        self._post(hwnd, up, self._mk(), at, True, held=self._up(shared, vk) if rests else None)
                        self.api.caught_up(hwnd)
                        if users and shared and not held:  # both went as one: an app that asks for the button itself sees it go up with the next move
                            self._post(hwnd, w.WM_MOUSEMOVE, self._mk(), at, True, held=self._up(shared, vk))
                            self.api.caught_up(hwnd)
                    finally:
                        if shared:
                            self._count((vk,), False)
                            self.api.share(hwnd, False)
                    self.sleep(OVER)
            finally:
                if covered:
                    self.api.shield(0)
        self._mine(hwnd)
        self._front_then = front
        self._keep_front(front, hwnd)
        if way == MESSAGE and gone:
            raise LetGo

    def hovers(self, x: int, y: int) -> None:
        """NotOwn: with no button down only the user's own pointer lies over a thing. A window that hears of any other one is told by
        the system in the same moment that it has left, so a menu that opens under the pointer doesn't."""
        if self._down is None:
            raise NotOwn("what shows under the pointer shows only under the user's own")

    def scroll(self, delta: int, x: int | None = None, y: int | None = None, sideways: bool = False) -> None:
        """delta: 120 is one notch, up or to the right."""
        x, y = (int(x), int(y)) if x is not None and y is not None else (self.at or self.api.cursor())
        hwnd = self._window(x, y)
        front, way = self._front(), self._way(hwnd, "scroll")
        self._worked = self.api.root(hwnd)
        self._moved(x, y, show=False)
        if way == ELEMENT:
            self._no_grip()
            with self._behind(self.api.root(hwnd)):
                done = self.elements.scroll(x, y, delta / 120, sideways)
            self._keep_front(front, hwnd)
            if not done:
                self._sent.pop()
                raise NotOwn("nothing at that point can be scrolled by ALICE's own hand")
            return
        shared = bool(self._grip) and self.api.share(hwnd, True)
        if shared:
            self._count((), True)
            self._tell(hwnd)
        while delta:  # an app reads a signed 16 bit number
            part = max(-120 * 20, min(120 * 20, int(delta)))
            self._post(hwnd, w.WM_MOUSEHWHEEL if sideways else w.WM_MOUSEWHEEL, (part & 0xFFFF) << 16 | self._mk(), _pack(x, y))
            delta = int(delta) - part
        if shared:
            self.api.caught_up(hwnd)
            self._count((), False)
            self.api.share(hwnd, False)

    # ------------------------------------------------------------------ a finger
    def _finger(self, d: dict[str, Any], flags: int) -> None:
        """One frame. The system's pointer jumps to a finger in some toolkits (WPF, WinForms): it goes back at once."""
        with self._lock:
            x, y = d["at"]
            before = self.api.cursor()
            if before != d.get("jumped"):
                d["users"] = before
            self.api.pointer(d.get("kind", w.PT_TOUCH), x, y, flags)
            after = self.api.cursor()
            if after != before and max(abs(after[0] - x), abs(after[1] - y)) <= 2:
                d["jumped"] = after
                self.api.put_cursor(*d["users"])

    def _touch_down(self, d: dict[str, Any]) -> None:
        pen = d.get("kind") == w.PT_PEN
        button = w.SECOND if d["button"] == "right" else w.FIRST
        d["flags"] = w.INRANGE | w.INCONTACT | button
        d["root"] = self.api.root(d["hwnd"])
        self._hold_back(d["root"])
        try:
            if pen:
                self._finger(d, w.INRANGE | w.UPDATE)
            self._finger(d, d["flags"] | w.DOWN)
        except OSError as e:
            self._down = None
            self._let_front(d["root"])
            raise NotOwn(str(e)) from None

        def still() -> None:
            while not d.get("over"):
                time.sleep(ALIVE)
                try:
                    if not d.get("over"):
                        self._finger(d, d["flags"] | w.UPDATE)
                except OSError:
                    return

        threading.Thread(target=still, name="alice-finger", daemon=True).start()

    def _touch_up(self, d: dict[str, Any]) -> None:
        d["over"] = True
        self._lifted = self.clock()
        try:
            self._finger(d, w.UP | (w.INRANGE if d.get("kind") == w.PT_PEN else 0))
            if d.get("kind") == w.PT_PEN:
                self._finger(d, w.UPDATE)
        except OSError:
            pass  # Windows lifted it already
        finally:
            self._let_front(d["root"])

    # ------------------------------------------------------------------ keyboard
    def keyboard_window(self) -> int:
        """The top window ALICE types into: the one she clicked last, until the user goes to another one; then the user's. Never
        one of ALICE's own. 0: there is none."""
        front = self.api.foreground()
        if self.window and not self.api.alive(self.window):
            self.window, self._below = self._below, 0
        if self.window and self.api.alive(self.window) and self.clock() - self._window_since < STAYS_MINE and front in (self._front_then, self.window):
            return self.window
        if front and not _alices(self.api.title(front)):
            return front
        from alice.reflex import observers

        behind = next(iter(observers.user_windows()), None)
        return int(getattr(behind, "handle", 0) or 0)

    def _wake(self, hwnd: int) -> None:
        """Active for its own thread, so that something in it can have the keyboard. The front stays."""
        shared = self.api.share(hwnd, True)
        try:
            self.api.activate(hwnd)
        finally:
            if shared:
                self.api.share(hwnd, False)

    def _field(self, what: str) -> tuple[int, int]:
        """(the window the keys go to, its top window)."""
        self._emergency()
        root = self.keyboard_window()
        if not root:
            raise ToolError("no window has the keyboard; click where to type first")
        if self.api.hung(root):
            raise ToolError(f"'{self.api.title(root)}' does not respond; nothing was typed. Wait, then look again.")
        root = self.api.popup(root)
        inner = self.api.child(root, "Windows.UI.Core.CoreWindow") or root  # an app in a frame of the system's
        focus, _capture = self.api.gui(inner)
        if not focus:  # not in front, so nothing in it has the keyboard: active for itself, it gives it to its last field
            self._wake(inner)
            focus, _capture = self.api.gui(inner)
        self._worked = root
        if self.window == root:
            self._window_since = self.clock()
        return focus or inner, root

    def keys(self, names: list[str], vks: list[int], seconds: float | None = None, rest: Callable[[float], Any] | None = None) -> None:
        """One key or combination, down for `seconds` (None: a tap)."""
        wanted = frozenset(names)
        if wanted & SYSTEM_KEYS or wanted in SYSTEM_COMBOS:
            raise NotOwn(f"{'+'.join(names)} is Windows' own, not the app's", system=True)
        front = self._front()
        hwnd, root = self._field("keys")
        self._way(root, "keys")
        vks = [*(vk for vk in self._grip.values() if vk not in vks), *vks]
        mods = [vk & 0xFF for vk in vks if vk & 0xFF in MODIFIERS]
        self._keyed = True
        if (left := self._lifted + TOUCHED - self.clock()) > 0:
            self.sleep(left)
        alt = 0x12 in mods and 0x11 not in mods
        down_msg, up_msg = (w.WM_SYSKEYDOWN, w.WM_SYSKEYUP) if alt else (w.WM_KEYDOWN, w.WM_KEYUP)
        rest = rest or self.sleep
        shared = self.api.share(hwnd, True)
        done: list[int] = []

        def lp(vk: int, up: bool, again: bool = False) -> int:
            return (1 | self.api.scan(vk) << 16 | (1 << 24 if vk in EXTENDED else 0) | (1 << 29 if alt else 0)
                    | (0xC0000000 if up else 0x40000000 if again else 0))

        try:
            for vk in (v & 0xFF for v in vks):
                if shared:
                    self.api.held(MODIFIERS.get(vk, (vk,)), True)
                done.append(vk)
                self._post(hwnd, down_msg, vk, lp(vk, False))
            last = done[-1]
            if seconds is None or seconds <= REPEAT_AFTER or last in MODIFIERS:
                rest(PRESS if seconds is None else max(PRESS, seconds))
                if len(done) > 1:
                    self.api.caught_up(hwnd)  # it asks for Ctrl when it comes to the other key
            else:
                rest(REPEAT_AFTER)
                end = self.clock() + seconds - REPEAT_AFTER
                while self.clock() < end:
                    self._post(hwnd, down_msg, last, lp(last, False, again=True))
                    rest(REPEAT)
        finally:
            for vk in reversed(done):
                self.api.post(hwnd, up_msg, vk, lp(vk, True))
            self.sleep(OVER)
            if shared:
                for vk in done:
                    self.api.held(MODIFIERS.get(vk, (vk,)), False)
                self.api.share(hwnd, False)
        self._keep_front(front, root)

    def text(self, text: str, pace: float = 0.0) -> None:
        """Characters as they are, on any keyboard layout. A new line is Enter."""
        front = self._front()
        hwnd, root = self._field("text")
        way = self._way(hwnd, "text")
        if way == ELEMENT and not self._keyed:
            with self._behind(root):
                done = self.elements.write(self.at, text)
            self._keep_front(front, root)
            if done:
                return
        for line_no, line in enumerate(text.replace("\r\n", "\n").split("\n")):
            if line_no:
                self.keys(["enter"], [0x0D])
            units = memoryview(line.encode("utf-16-le")).cast("H")  # an emoji is two of them
            began = self.clock()
            for n, unit in enumerate(units, 1):
                self._post(hwnd, w.WM_CHAR, unit, 1)
                if n % 8 == 0:  # no faster than an app shows them: what waits in it would still appear after "dur"
                    self.api.caught_up(hwnd)
                    self.sleep(max(0.0, began + n * max(pace, PACE) - self.clock()))

    # ------------------------------------------------------------------ for the checks in front of the hand
    def turn_to(self, hwnd: int) -> None:
        """Her keyboard goes to this window now."""
        self.window, self._window_since, self._front_then = self.api.root(hwnd) or hwnd, self.clock(), self._front()
        self._worked = self.window

    def window_now(self) -> tuple[int, ...]:
        """The window she works in, for the watch over the user's own hand there."""
        return tuple(h for h in (self.window, self._worked, self.api.over) if h)

    def users_window(self) -> tuple[int, int, int, int] | None:
        front = self.api.foreground()
        if not front or not self._worked or front == self._worked or self.api.pid(front) == self.api.pid(self._worked):
            return None
        return self.api.rect(front)

    def types_elsewhere(self) -> bool:
        """Does her keyboard go to a window other than the user's?"""
        return self.keyboard_window() != self.api.foreground()

    def field(self) -> tuple[str, str]:
        """(name, role) of the field she would type into, in a window that is not the user's: "password" when it hides its text, or
        when it may be one of those and can't be told apart."""
        root = self.keyboard_window()
        focus, _capture = self.api.gui(self.api.popup(root)) if root else (0, 0)
        if focus and self.api.hides_text(focus):
            return "", "password"
        return self.elements.field(root, self.at if self.window == root else None)

    @contextmanager
    def quietly(self, hwnd: int) -> Iterator[None]:
        front, root = self._front(), self.api.root(hwnd) or hwnd
        with self._behind(root):
            yield
        self._keep_front(front, hwnd)
        self.window, self._window_since, self._front_then = root, self.clock(), front
        self._worked = root

    # ------------------------------------------------------------------ the end of a step
    def rest(self) -> None:
        """Nothing stays down when a step is over, however it ended."""
        if self._down is not None:
            try:
                self.mouse_up()
            except (NotOwn, ToolError):
                pass  # not hers to let go any more


def _real() -> Any:
    from alice.modes import own

    return own.real()


def _alices(title: str) -> bool:
    import re

    return re.search(r"\bALICE\b", title) is not None


def _pack(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _show(x: int, y: int) -> None:
    """ALICE's pointer on the screen goes where her input goes."""
    from alice.hud import views

    try:
        views.pointer_at(x, y)
    except Exception:  # noqa: BLE001 - a picture: no HUD, no pointer
        pass


