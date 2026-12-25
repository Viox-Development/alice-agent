"""ALICE's own hand on Linux X11 (#1827), in Background mode: a second pointer and a second keyboard, with a place, a focus and grabs
of their own (alice/modes/own/x11_api.py). What the user does with theirs and the window in front stay as they are.

The pair is there only while she works. It goes when her turn is over, at Stop, when nothing came for a while and when ALICE closes; one
that a crash left behind goes at the next start. What it can't do is refused (`NotOwn`): the user's mouse is never used instead."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from alice.modes.own import LetGo, NotOwn
from alice.modes.own.base import OwnHand, alices
from alice.tools.base import ToolError

BUTTONS = {"left": 1, "middle": 2, "right": 3}
KEYSYMS = {"enter": 0xFF0D, "tab": 0xFF09, "escape": 0xFF1B, "backspace": 0xFF08, "delete": 0xFFFF, "insert": 0xFF63, "space": 0x20,
           "home": 0xFF50, "left": 0xFF51, "up": 0xFF52, "right": 0xFF53, "down": 0xFF54, "pageup": 0xFF55, "pagedown": 0xFF56, "end": 0xFF57,
           "apps": 0xFF67, "menu": 0xFF67, "pause": 0xFF13, **{f"f{n}": 0xFFBD + n for n in range(1, 25)}}
MODIFIERS = {"shift": (0xFFE1, 1), "ctrl": (0xFFE3, 4), "alt": (0xFFE9, 8)}  # keysym of the left one, its bit
SYSTEM_KEYS = frozenset({"win", "winleft", "winright", "command", "printscreen", "prtsc", "prtscr", "prntscrn", "capslock", "numlock", "scrolllock",
                         "volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack", "stop", "sleep"})
# The desktop's own on GNOME, KDE and Xfce. It would do them to the window that is in front, and that is the user's
DESKTOPS = frozenset({"tab", "escape", "space", *(f"f{n}" for n in range(1, 13))})
MENUS = frozenset({"enter", "space", "apps", "menu", "f4", "f10", "down"})  # keys that may open one
PRESS = 0.02  # s a button is down in a click
OVER = 0.01  # s between coming over a thing and pressing it
PACE = 0.004  # s for a character
READS = 0.3  # s for what is still on its way to the app
CATCHES = 0.2  # s an app has to open a menu that takes the user's mouse too
STAYS_MINE = 60.0  # s the window ALICE clicked last has her keyboard
IDLE = 20.0  # s without an input of hers after which her pointer leaves the screen
AGAIN = 3.0  # s until an app that didn't answer is asked again, so that the pair can go
WATCH_FRONT = 0.8  # s after an input in which a window it opened is sent back behind the user's
BACK = 0.5  # s the user's window has to be in front again
NOTCHES = 60  # of the wheel in one input
BESIDE = 9  # px outside a window: a button let go there is not pressed


class XHand(OwnHand):
    only_hers = True  # nothing of pyautogui's that would send goes past this hand (alice/modes/own/pointer.py)

    def __init__(self, api: Any, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 show: Callable[[int, int], Any] | None = None):
        super().__init__(api, clock, sleep, show)
        self._pressed = 0  # the window she last pressed in, until her pointer has left it
        self._window_since = 0.0
        self._front_then = 0
        self._busy = threading.RLock()  # held while a step is under way: the pair doesn't go in the middle of one
        self._timer: threading.Timer | None = None
        self._watch = 0
        self._codes: dict[str, int] = {}  # of the keys that are held

    # ------------------------------------------------------------------ the pair comes and goes
    def begin(self) -> None:
        self._busy.acquire()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def end(self) -> None:
        self._later(IDLE)
        self._busy.release()

    def _later(self, seconds: float) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(seconds, self.leave)
        self._timer.daemon = True
        self._timer.start()

    def leave(self) -> None:
        if not self._busy.acquire(timeout=2.0):
            return  # a step is under way; it asks again when it ends
        try:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._let_all_go()
            for _ in range(3):
                if not self.api.caught():
                    break
                self._tap("escape")  # a menu she left open
                self.sleep(0.05)
            if not self.api.drop():
                self._later(AGAIN)
        except Exception:  # noqa: BLE001 - the X server has gone, and the pair with it
            pass
        finally:
            self._busy.release()

    def free(self) -> None:
        """ALICE closes."""
        self.leave()
        try:
            self.api.tidy()
        except Exception:  # noqa: BLE001 - the X server has gone
            pass

    def _let_all_go(self) -> None:
        self.let_go()
        self._down = None
        for name in list(self._codes):
            self._lift(name)

    def _there(self) -> None:
        self._emergency()
        try:
            if self.api.ensure():
                for name in self._grip:
                    self._sink(name)
        except OSError as e:
            raise NotOwn(f"ALICE has no mouse and keyboard of her own here: {e}") from None

    # ------------------------------------------------------------------ where
    def _go(self, x: int, y: int) -> Any:
        """Her pointer to that point, and what lies there."""
        self._there()
        self.api.move(x, y)
        place = self.api.under()
        if not place.client:
            raise NotOwn("there is no window at that point")
        if not place.inside:
            raise NotOwn("the title bar and the frame of a window belong to the desktop, which would bring that window to the front")
        if self.api.hung(place.client):
            raise ToolError(f"'{self.api.title(place.client)}' does not respond; nothing was sent. Wait, then look again.")
        self._mine(place.client)
        return place

    def _mine(self, client: int, clicked: bool = True) -> None:
        """She works in this window from now on. clicked: and her keyboard stays there."""
        api, app, front = self.api, self.api.app(client), self.api.active()
        if self._worked and api.app(self._worked) != app:
            api.forget(api.app(self._worked))
        if api.managed(client):
            if clicked or client == self.window:
                self.window, self._window_since = client, self.clock()
            if clicked:
                self._front_then = front
            self._worked = client
            if client != front:
                api.focus(client, True)
        elif not self._worked or api.app(self._worked) != app:
            self._worked = client

    def _keep_front(self, front: int) -> None:
        """A window that opens because of her input comes to the front as any new one, and the user would type into it: theirs is
        brought back. Not when they clicked somewhere themselves, nor for a window of the app they are in."""
        app = self.api.app(self._worked)
        if not front or self.api.app(front) == app:
            return
        self._watch += 1
        mine = self._watch

        def watch() -> None:
            end = time.monotonic() + WATCH_FRONT
            try:
                while time.monotonic() < end and mine == self._watch and not self.api.user_presses():
                    now = self.api.active()
                    if now != front and now and self.api.app(now) == app and self.api.alive(front):
                        self.api.bring_back(front)
                        time.sleep(0.03)
                    time.sleep(0.004)
            except Exception:  # noqa: BLE001 - the X server has gone
                pass

        threading.Thread(target=watch, name="alice-front", daemon=True).start()

    # ------------------------------------------------------------------ mouse
    def move(self, x: int, y: int) -> None:
        self._there()
        self.api.move(int(x), int(y))
        self._moved(x, y)
        if self._takes_the_users():
            self.mouse_up()  # not at the end of a long stroke: the user's mouse is not theirs as long as it lasts

    def _takes_the_users(self) -> bool:
        """Does the app hold every mouse on the screen while ALICE's button is down? Chromium does, from the press on, and any
        app that carries something to be dropped elsewhere."""
        d = self._down
        return d is not None and "caught" in d and not d["caught"] and not d.get("lifted") and self.api.users_caught() and not self.api.user_presses()

    def hovers(self, x: int, y: int) -> None:
        """Her pointer is one like the user's: what shows under a pointer shows under hers."""

    def _press(self, button: int, place: Any) -> None:
        from alice.safety.killswitch import held_tracker

        held_tracker.register_callback(self.let_go)  # double Esc lifts it, whatever this thread is doing
        self._pressed = place.client
        self.api.press(button, place.deepest)

    def _release(self, button: int) -> None:
        from alice.safety.killswitch import held_tracker

        held_tracker.unregister_callback(self.let_go)
        self.api.release(button)

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1, interval: float = 0.0) -> None:
        x, y = int(x), int(y)
        if clicks <= 0:
            return self.move(x, y)
        front = self.api.active()
        place, code = self._go(x, y), BUTTONS[button]
        self._moved(x, y, show=False)
        caught = self.api.users_caught()
        self.sleep(OVER)
        stands = self.stands if clicks == 1 and button == "left" else None
        for n in range(clicks):
            if n:
                self.sleep(max(interval - PRESS, OVER))
            self._down = {"button": code}
            gone = False
            self._press(code, place)
            try:
                self.sleep(PRESS)
                if gone := stands is not None and not stands():
                    left, top, _right, _bottom = self.api.rect(place.client)
                    self.api.move(left - BESIDE, top - BESIDE)
            finally:
                self._down = None
                self._release(code)
            if gone:
                self.api.move(x, y)
                raise LetGo
        self._keep_front(front)
        self._catches(caught, front)

    def mouse_down(self, x: int, y: int, button: str = "left") -> None:
        if self._down is not None:
            self.mouse_up()
        x, y = int(x), int(y)
        front = self.api.active()
        place = self._go(x, y)
        self._moved(x, y)
        self._down = {"front": front, "button": BUTTONS[button], "caught": self.api.users_caught()}
        self.sleep(OVER)
        self._press(BUTTONS[button], place)

    def mouse_up(self) -> None:
        taken = self._takes_the_users()
        d, self._down = self._down, None
        if d is None or d.get("lifted"):
            return
        try:
            if taken:
                self._tap("escape")  # before the button goes up, so that nothing is dropped
                raise NotOwn("while a button is down this app holds every mouse on the screen, the user's too, so it was let go again at once. "
                             "Look whether the beginning left a mark")
        finally:
            self._release(d["button"])
        self._keep_front(d["front"])
        self._catches(d["caught"], d["front"])

    def let_go(self) -> None:
        """An abort, from any thread: what is down goes up now."""
        d = self._down
        if d is not None and not d.get("lifted"):
            d["lifted"] = True
            self.api.release(d["button"])

    def _catches(self, before: bool, front: int) -> None:
        """Some toolkits open a menu by catching every pointer there is (Qt), or the one they take for the only one (Tk), and the
        keyboard with it. The user's would then belong to the menu until that closes, so it is closed at once, and said."""
        if before:
            return  # it was caught already: the user has a menu open, or a button down
        end = self.clock() + CATCHES
        while self.clock() < end:
            if self.api.user_presses():
                return  # theirs
            if self.api.users_caught() and not self.api.user_presses():
                self.sleep(0.004)
                if self.api.users_caught() and not self.api.user_presses():  # not a click of theirs between two looks
                    break
            self.sleep(0.004)
        else:
            return
        for n in range(6):
            if n % 2:  # it may read only the keyboard it has caught, and that is the user's: told by a message then, no key of theirs
                self.api.tell_escape(self._worked, self._code("escape")[0])
            else:
                self._tap("escape", quick=True)
            self.sleep(0.03)
            if not self.api.users_caught():
                break
        end = self.clock() + BACK
        while front and self.clock() < end and (self.api.active() != front or self.api.users_caught()):
            self.api.bring_back(front)  # a menu that took the keyboard gives it to its own window
            self.sleep(0.03)
        raise NotOwn("the menus of this app take every mouse on the screen, the user's too, so it was closed again. "
                     "A shortcut of the app may do the same")

    def scroll(self, delta: int, x: int | None = None, y: int | None = None, sideways: bool = False) -> None:
        """delta: notches, up or to the right."""
        x, y = (int(x), int(y)) if x is not None and y is not None else (self.at or self.api.cursor())
        place = self._go(x, y)
        if self._pressed == place.client and self._down is None:  # Firefox hears no wheel after a press until the pointer has left its window once
            self._pressed = 0
            self.api.away()
            place = self._go(x, y)
            self.sleep(OVER)
        self._moved(x, y, show=False)
        code = (7 if delta > 0 else 6) if sideways else (4 if delta > 0 else 5)
        for _ in range(min(NOTCHES, abs(int(delta)))):
            self.api.press(code, place.deepest)
            self.api.release(code)

    # ------------------------------------------------------------------ keys that stay down
    def hold(self, name: str) -> Callable[[], None]:
        """Shift, Ctrl or Alt down on her keyboard until what comes back is called."""
        from alice.safety.killswitch import held_tracker

        self._there()
        self._grip[name] = self.HOLDS[name]
        self._sink(name)

        def up() -> None:
            held_tracker.unregister_callback(up)
            self._grip.pop(name, None)
            self._lift(name)

        held_tracker.register_callback(up)
        return up

    def _sink(self, name: str) -> None:
        self._codes[name] = self._code(name)[0]
        self.api.key(self._codes[name], True)

    def _lift(self, name: str) -> None:
        if (code := self._codes.pop(name, None)) is not None:
            self.api.key(code, False)

    # ------------------------------------------------------------------ keyboard
    @staticmethod
    def codes(names: list[str]) -> list[int | None]:
        """1 for a name that is a key, None for one that is none: which key it is depends on the layout at that moment."""
        return [1 if len(n) == 1 or n in KEYSYMS or n in MODIFIERS or n in SYSTEM_KEYS else None for n in names]

    def _code(self, name: str) -> tuple[int, bool]:
        if len(name) == 1:
            return self.api.char(name, self.window)
        keysym = MODIFIERS[name][0] if name in MODIFIERS else KEYSYMS[name]
        if (found := self.api.find(keysym)) is None:
            raise NotOwn(f"the user's keyboard layout has no key '{name}'")
        return found

    def _tap(self, name: str, quick: bool = False) -> None:
        code, _shift = self._code(name)
        with _hers(name):
            self.api.key(code, True)
            if not quick:
                self.sleep(OVER)
            self.api.key(code, False)

    def keyboard_window(self) -> int:
        """The window ALICE types into: the one she clicked last, until the user goes to another one; then the user's. 0: none."""
        front = self.api.active()
        if self.window and self.api.alive(self.window) and self.clock() - self._window_since < STAYS_MINE and front in (self._front_then, self.window):
            return self.window
        return front if front and not alices(self.api.title(front)) else 0

    def _field(self) -> int:
        """Her pointer lies over the window that gets the keys: her keyboard goes where that is."""
        self._there()
        root = self.keyboard_window()
        if not root:
            raise ToolError("no window has the keyboard; click where to type first")
        root = self.api.dialog(root)
        if self.api.hung(root):
            raise ToolError(f"'{self.api.title(root)}' does not respond; nothing was typed. Wait, then look again.")
        self._mine(root, clicked=False)
        if not self._is_over(root):
            left, top, right, bottom = self.api.rect(root)
            for n in range(25):  # any place of it that no other window covers
                x, y = left + (right - left) * (2 * (n * 7 % 5) + 1) // 10, top + (bottom - top) * (2 * (n // 5) + 1) // 10
                if self.api.client(self.api.top_at(x, y)) == root:
                    self.api.move(x, y)
                    if self._is_over(root):
                        break
            else:
                raise NotOwn(f"'{self.api.title(root)}' is covered by other windows, and her keys go to the window that is seen under her pointer")
        self.api.layout()
        return root

    def _is_over(self, root: int) -> bool:
        there = self.api.under()
        return there.client == root or bool(there.client) and self.api.app(there.client) == self.api.app(root) and not self.api.managed(there.client)

    def keys(self, names: list[str], vks: list[int], seconds: float | None = None, rest: Callable[[float], Any] | None = None) -> None:
        """One key or combination, down for `seconds` (None: a tap)."""
        wanted, mods = frozenset(names), sum(MODIFIERS[n][1] for n in {*names, *self._grip} if n in MODIFIERS)
        said = "+".join(names)
        if wanted & SYSTEM_KEYS or mods & 8 and (mods & 4 or wanted & DESKTOPS) or mods & 4 and "escape" in wanted:
            raise NotOwn(f"{said} is the desktop's own, not the app's", system=True)
        self._field()
        down: list[int] = []
        plan = []
        for name in names:
            code, shift = self._code(name)
            if shift and "shift" not in {*names, *self._grip}:
                plan.insert(0, self._code("shift")[0])
            plan.append(code)
        if self.api.wm_takes(plan[-1], mods):
            raise NotOwn(f"{said} is a shortcut of the desktop, not the app's", system=True)
        caught, front = self.api.users_caught(), self.api.active()
        with _hers(*names):
            try:
                for code in plan:
                    down.append(code)
                    self.api.key(code, True)
                (rest or self.sleep)(PRESS if seconds is None else max(PRESS, seconds))
            finally:
                for code in reversed(down):
                    self.api.key(code, False)
        self._keep_front(front)
        if mods & 8 or wanted & MENUS:
            self._catches(caught, front)

    def text(self, text: str, pace: float = 0.0) -> None:
        """Characters as they are, on any keyboard layout. A new line is Enter."""
        root = self._field()
        top, shift, done = self.api.top(), self._code("shift")[0], 0
        for part in self.api.parts(text.replace("\r\n", "\n")):
            if done:  # letters of the next part take the keys of this one, which the app has to have read
                self.sleep(READS)
            for c in dict.fromkeys(part):
                if c not in "\n\t":
                    self.api.char(c, root)  # all it needs first, so that the desktop is not busy with new keys in the middle
            for c in part:
                code, upper = self._code({"\n": "enter", "\t": "tab"}.get(c, c))
                if self.api.top() != top:
                    if not self._is_over(root):
                        raise ToolError(f"another window came over '{self.api.title(root)}' after {done} characters, so the rest was not typed. "
                                        "Look again.")
                    top = self.api.top()  # a list of suggestions of its own
                if upper:
                    self.api.key(shift, True)
                self.api.key(code, True)
                self.api.key(code, False)
                if upper:
                    self.api.key(shift, False)
                self.sleep(max(pace, PACE))
                done += 1
                if done % 24 == 0:  # no faster than the app reads: what waits in it would still appear after "dur"
                    self.api.answer([root])
            self.api.answer([root])

    # ------------------------------------------------------------------ for the checks in front of the hand
    def verdict(self, changed: bool | None) -> None:
        """There is one way here, so nothing is to be learned; the caller says that the screen showed nothing."""

    def turn_to(self, window: int) -> None:
        """Her keyboard goes to this window now."""
        if self.api.alive(window):
            self.window, self._window_since, self._front_then = window, self.clock(), self.api.active()

    def window_now(self) -> tuple[int, ...]:
        """The window she works in, for the watch over the user's own hand there."""
        return tuple(w for w in (self.window, self._worked) if w)

    def window_at(self, at: tuple[float, float] | None) -> tuple[int, str] | None:
        """The window under a point (None: the one with the user's keyboard) and its title. Asked only while she works here: in Drive
        mode nothing on this system looks it up."""
        if not self.api.pair:
            return None
        xid = self.api.active() if at is None else self.api.client(top) if (top := self.api.top_at(int(at[0]), int(at[1]))) else 0
        return (xid, self.api.title(xid)) if xid else None

    def whose(self, points: list[tuple[int, int]]) -> list[Any]:
        """The windows at these points, or the one her keys go to: for the apps the user keeps from her ([safety])."""
        from alice.safety.privacy import WindowInfo

        found = [self.api.client(top) if (top := self.api.top_at(*p)) else 0 for p in points] if points else [self.api.dialog(self.keyboard_window())]
        front = self.api.active()
        return [WindowInfo(self.api.title(w), self.api.process(w), None, w == front) for w in found if w]

    def users_window(self) -> tuple[int, int, int, int] | None:
        front = self.api.active()
        if not front or not self._worked or self.api.app(front) == self.api.app(self._worked):
            return None
        try:
            return self.api.rect(front)
        except Exception:  # noqa: BLE001 - it has just closed
            return None

    def types_elsewhere(self) -> bool:
        """Does her keyboard go to a window other than the user's?"""
        return self.keyboard_window() != self.api.active()

    def field(self) -> tuple[str, str]:
        return "", ""

    @contextmanager
    def quietly(self, window: int) -> Iterator[None]:
        yield


@contextmanager
def _hers(*names: str) -> Iterator[None]:
    """The kill switch hears her Esc as well; two of them are not the user's double Esc."""
    from alice.safety.killswitch import global_kill_switch

    with global_kill_switch.own_esc(list(names)):
        yield
