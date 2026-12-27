"""With two monitors: which one ALICE is on.

She sees one monitor, and every point she gives is a point of it. It used to be worked out anew for each picture and each step
from the window in front, and the window in front changes for many reasons that have nothing to do with her job:

- she has a mouse of her own, so the user goes on in another window, most often on the other monitor: the window in front is
  theirs, and her pictures went there while she worked here;
- a window she closes hands the front to the next one, wherever that is; a call, a game or a message takes it by itself, and
  most often in the middle of one of her steps;
- a small player that stays on top of everything counted as the window behind the Live bar.

Between the picture and the click the monitor could change too, and the point landed on the other one.

So the job has a place. It begins where the user is when they ask, and stays there. It goes to the other monitor when *she*
goes there: a window she opens or brings to the front, a window of hers that is moved, or `look` with a screen, because the
user means that one. When nobody can say whether a window on the other monitor came up because of her, she stays, and is told of
it: going along by mistake is what the user notices. When a window that took her there closes, she is back. She is told which monitors there are, what is on the other one, and when her place has changed. A point is
read on the monitor of the picture it was chosen from.

With one monitor nothing here does anything. What the user's own hand did is told by alice/modes/drive.py, which listens to it.
"""

from __future__ import annotations

import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

Monitor = dict[str, int]  # as mss has it: left, top, width, height
Rect = tuple[int, int, int, int]  # left, top, right, bottom

KEEP = 90.0  # s after her last step in which the next request is taken to be about the same place, unless the user has gone elsewhere
AFTER = 5.0  # s after a step in which a window that comes to the front is taken for its doing...
OPENS = 30.0  # s ...and after one that starts a program
SWITCHED = 3.0  # s: a window that comes to the front so soon after the user's own click there, Alt+Tab or Win is theirs
PICTURES = 12  # whose monitor is remembered
TITLES, LENGTH = 4, 60  # windows of another monitor she is told of, and how much of a title
HANGS = 60.0  # s after which a step that never came back no longer holds her where she is
SHELL = ("explorer.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe")  # Start, the taskbar
STARTS = {"windows": ("open", "navigate"), "youtube": ("play",)}
ON_SCREEN = ("reflex", "hands", "play", "sketch", "ui_act", "ui_elements", "computer", "computer_task", "windows", "youtube", "spotify")


@dataclass
class Window:
    handle: int
    title: str
    rect: Rect


@dataclass
class Program:
    """The process a window belongs to."""

    pid: int
    name: str  # "explorer.exe"
    began: float  # time.time


class Desk:
    """What the system says about windows (Windows). A test puts its own in its place."""

    def count(self) -> int:
        """How many monitors there are."""
        if sys.platform != "win32":
            return 1
        try:
            import ctypes

            return int(ctypes.windll.user32.GetSystemMetrics(80))  # SM_CMONITORS
        except Exception:  # noqa: BLE001 - not known: as before
            return 1

    def windows(self) -> list[Window]:
        """What the user can see, from the front to the back, without ALICE's own."""
        from alice.reflex import observers

        return [Window(int(w.handle), str(w.title), w.rect) for w in observers.user_windows(job=False) if w.handle and w.rect]

    def front(self) -> Window | None:
        """The window the user is in. With one of ALICE's own in front, the one they used before it."""
        from alice.reflex import observers

        found = self.window(self._foreground())
        if found is not None and found.title.strip() not in (observers.BAR_TITLE, "ALICE", "Program Manager", ""):
            return found
        return next(iter(self.windows()), None)

    @staticmethod
    def _foreground() -> int:
        import ctypes

        u = ctypes.windll.user32
        return int(u.GetAncestor(u.GetForegroundWindow(), 2) or 0)  # 2: GA_ROOT

    def window(self, handle: int) -> Window | None:
        """None: it is gone, hidden or minimized."""
        import ctypes
        from ctypes import wintypes

        u, h, r = ctypes.windll.user32, wintypes.HWND(handle), wintypes.RECT()
        if not handle or not u.IsWindowVisible(h) or u.IsIconic(h) or not u.GetWindowRect(h, ctypes.byref(r)):
            return None
        cloaked = wintypes.DWORD()  # the Start menu is there all the time, only not shown
        ctypes.windll.dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)  # DWMWA_CLOAKED
        if cloaked.value:
            return None
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        return Window(int(handle), buf.value, (r.left, r.top, r.right, r.bottom))

    def program(self, handle: int) -> Program | None:
        import ctypes
        import os
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        k.OpenProcess.restype, k.OpenProcess.argtypes = wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.GetProcessTimes.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(pid))
        p = k.OpenProcess(0x1000, False, pid.value) if pid.value else None  # PROCESS_QUERY_LIMITED_INFORMATION
        if not p:
            return None
        try:
            t = [wintypes.FILETIME() for _ in range(4)]
            size, path = wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
            if not k.GetProcessTimes(p, *map(ctypes.byref, t)):
                return None
            k.QueryFullProcessImageNameW(p, 0, path, ctypes.byref(size))
            # 100 ns since 1601
            return Program(pid.value, os.path.basename(path.value).lower(), ((t[0].dwHighDateTime << 32) + t[0].dwLowDateTime) / 1e7 - 11644473600)
        finally:
            k.CloseHandle(p)

    def everything(self) -> set[int]:
        """Every window there is, seen or not."""
        import ctypes
        from ctypes import wintypes

        out: set[int] = set()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
        def each(h: Any, _l: Any) -> bool:
            out.add(int(h))
            return True

        ctypes.windll.user32.EnumWindows(each, 0)
        return out

    def under(self, x: float, y: float) -> tuple[int, str]:
        """The window at a point, and what kind it is."""
        import ctypes

        from alice.modes import drive

        found = drive._window_at((x, y))
        if found is None:
            return 0, ""
        buf = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetClassNameW(found[0], buf, 64)
        return found[0], buf.value

    def hers(self) -> int:
        """The window ALICE's own mouse and keyboard were last in; 0: she has none, or it is gone."""
        from alice.modes import own

        hand = own._last
        for h in (getattr(hand, "_worked", 0), getattr(hand, "window", 0)) if hand is not None else ():
            if h and self.window(int(h)) is not None:
                return int(h)
        return 0

    def own_hand(self) -> bool:
        from alice.modes import own

        return own._last is not None

    def users_hand(self) -> tuple[float, tuple[float, float] | None, float]:
        """When and where the user last clicked, and when they last pressed Alt or Win (time.monotonic)."""
        from alice.modes import drive

        m = drive.monitor
        return m.clicked_at, m.clicked, m.switching_at


@dataclass
class Place:
    """Where the job is."""

    monitor: tuple[int, int, int, int] | None = None  # left, top, width, height
    window: int = 0
    front: int = 0  # the window in front as it was looked at last
    front_then: int = 0  # ...and when her last step was over
    working: bool = False
    steps: int = 0  # steps that are being done now
    began: float = -1e9  # the last of them
    brought: int = 0  # the window a tool of hers has just brought to the front, or found there (alice/tools/desktop.py)
    ended: float = -1e9  # her last step
    reach: float = AFTER
    before: set[int] = field(default_factory=set)  # the windows there were when her last step began
    first: int = 0  # the window in front then
    looked: float = -1e9
    began_wall: float = 0.0  # `began` as the system's clock has it, to compare with when a program was started
    came_from: tuple[int, tuple[int, int, int, int]] | None = None  # the window and monitor she was at before a window took her to another one
    unasked: int = 0  # a window on another monitor that came to the front, not known to be her doing
    told: tuple[int, int, int, int] | None = None  # the monitor she knows she is on


def key(m: Monitor) -> tuple[int, int, int, int]:
    return m["left"], m["top"], m["width"], m["height"]


def on(monitors: list[Monitor], rect: Rect | None) -> Monitor | None:
    """The one of mss' monitors with the largest part of this window. None: it is on none."""
    if rect is None:
        return None

    def shared(m: Monitor) -> int:
        w = min(rect[2], m["left"] + m["width"]) - max(rect[0], m["left"])
        h = min(rect[3], m["top"] + m["height"]) - max(rect[1], m["top"])
        return w * h if w > 0 and h > 0 else 0

    best = max(monitors[1:], key=shared, default=None)
    return best if best is not None and shared(best) else None


class Screens:
    def __init__(self, desk: Any = None, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self.desk, self.clock, self.wall = desk or Desk(), clock, wall
        self.at = Place()
        self._lock = threading.RLock()
        self._pictures: deque[tuple[int, tuple[int, int, int, int]]] = deque(maxlen=PICTURES)

    # ------------------------------------------------------------------ which monitor
    def now(self, monitors: list[Monitor]) -> Monitor | None:
        """The monitor the job is on. None: it has no place, and the window in front decides."""
        if len(monitors) <= 2:
            return None
        with self._lock:
            try:
                if self.at.working:
                    self._follow(monitors)
                elif not self._goes_on():
                    front = self.desk.front()
                    return on(monitors, front.rect if front is not None else None)
            except Exception:  # noqa: BLE001 - the system doesn't tell: where it was
                pass
            return self._mine(monitors)

    def _mine(self, monitors: list[Monitor]) -> Monitor | None:
        return next((m for m in monitors[1:] if key(m) == self.at.monitor), None)

    def _goes_on(self) -> bool:
        """Nothing runs. Is what comes next about the place where she was last?"""
        at = self.at
        if at.monitor is None or self.clock() - at.ended > KEEP:
            return False
        front = self.desk.front()
        if front is None or front.handle not in (at.front_then, at.window):
            return False
        if front.handle == at.window or self.desk.own_hand():
            return True
        clicked, where, _switched = self.desk.users_hand()  # she had only looked at the other monitor, and the user goes on in their window
        return clicked <= at.ended or where is None or self.desk.under(*where)[0] != front.handle

    def _follow(self, monitors: list[Monitor]) -> None:
        at, was = self.at, self.at.looked
        at.looked = self.clock()
        front = self.desk.front()
        handle = front.handle if front is not None else 0
        if front is not None and handle and handle != at.front:
            if self._hers(handle, was):
                m = on(monitors, front.rect)
                if m is None or key(m) == at.monitor or self._related(handle):
                    self._to(front, monitors)
                else:
                    at.unasked = handle
            at.front = handle
        if at.brought and (found := self.desk.window(at.brought)) is not None:
            self._to(found, monitors)
        self._where(monitors)

    def _to(self, window: Window, monitors: list[Monitor]) -> None:
        at, m = self.at, on(monitors, window.rect)
        if m is not None and at.monitor is not None and key(m) != at.monitor and window.handle != at.window:
            at.came_from = at.window, at.monitor
        at.window = window.handle

    def _where(self, monitors: list[Monitor]) -> None:
        """Her window tells the monitor. One that took her to another monitor and is gone: back to where she came from."""
        at = self.at
        window = self.desk.window(at.window)
        if window is None and at.window and at.came_from is not None:
            at.window, at.monitor = at.came_from
            at.came_from = None
            window = self.desk.window(at.window)
        if window is not None and (m := on(monitors, window.rect)) is not None:
            at.monitor = key(m)

    def _related(self, handle: int) -> bool:
        """A window on another monitor came to the front while she did something. Is there more to say it is hers than the time?"""
        at = self.at
        if at.reach == OPENS and self.clock() - at.began <= AFTER:
            return True  # she has just told a program to open
        it = self.desk.program(handle)
        if it is None:
            return False
        if it.began >= at.began_wall - 0.5 or it.name in SHELL:
            return True  # started since; Start and the taskbar
        mine = [p for h in {at.window, self.desk.hers()} if h and (p := self.desk.program(h)) is not None]
        # Another window of the same program, or a new one from Start: one that was there already may only have been behind it
        return any(p.pid == it.pid or p.name in SHELL and handle not in at.before for p in mine)

    def _hers(self, handle: int, since: float) -> bool:
        """A window has come to the front. Because of what she did?"""
        at = self.at
        if not at.steps and self.clock() - at.ended > at.reach or self._users(handle, since):
            return False
        if self.desk.own_hand() and handle == at.first:
            return False  # the user's own window, in front again
        # The one she worked in has closed, and this one was there all along: Windows only had to put something in front
        if not at.window or self.desk.window(at.window) is not None or handle not in at.before:
            return True
        if (it := self.desk.program(at.window)) is not None and it.name in SHELL:
            at.unasked = handle  # Start has closed: is it what she chose there, or only what was in front before? She is told
        return False

    def _users(self, handle: int, since: float) -> bool:
        clicked, where, switched = self.desk.users_hand()
        lately = max(since, self.clock() - SWITCHED) - 0.3
        if switched > lately:
            return True
        if clicked <= lately or where is None:
            return False
        under, kind = self.desk.under(*where)
        return under == handle or kind in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")

    # ------------------------------------------------------------------ the job
    def asked(self, monitors: list[Monitor], busy: bool = False) -> None:
        """The user asks for something: where is it? `busy`: something of hers still goes on by itself."""
        if len(monitors) <= 2:
            return
        with self._lock:
            at = self.at
            if at.working and (busy or at.steps and self.clock() - at.began < HANGS):
                return
            at.working = False
            m = self.now(monitors)
            if m is None:
                return
            if key(m) != at.monitor or not self._goes_on():
                front = self.desk.front()
                at.monitor, at.window = key(m), front.handle if front is not None else 0
                at.told, at.came_from, at.unasked = key(m), None, 0
            self._begin()

    def _begin(self) -> None:
        front = self.desk.front()
        self.at.front = front.handle if front is not None else 0
        self.at.working, self.at.looked = True, self.clock()

    def over(self) -> None:
        """Nothing is left to do for the request."""
        with self._lock:
            if not self.at.steps:
                self.at.working = False

    @contextmanager
    def step(self, tool: str, action: str, monitors: Callable[[], list[Monitor]], note: list[str]) -> Iterator[None]:
        """Round a step that does something on the screen. What is put into `note` has to be told with its result."""
        if tool not in ON_SCREEN or self.desk.count() < 2:
            yield
            return
        try:
            there = monitors()
            with self._lock:
                at = self.at
                self._follow(there) if at.working else self.asked(there)
                at.first, at.before = at.front, self.desk.everything()
                hand, at.brought = self.desk.hers(), 0
                at.steps, at.began, at.began_wall = at.steps + 1, self.clock(), self.wall()
                at.reach = OPENS if action in STARTS.get(tool, ()) else AFTER
        except Exception:  # noqa: BLE001 - the system doesn't tell: the step is worth more
            yield
            return
        try:
            yield
        finally:
            with self._lock:
                try:
                    self._done(hand, there)
                except Exception:  # noqa: BLE001
                    pass
                at.steps, at.ended = max(0, at.steps - 1), self.clock()
            try:
                note += self._went(there)
            except Exception:  # noqa: BLE001
                pass

    def _done(self, hand: int, monitors: list[Monitor]) -> None:
        """`hand`: the window her own mouse and keyboard were in before the step."""
        at = self.at
        self._follow(monitors)
        front = self.desk.front()
        if at.brought and (found := self.desk.window(at.brought)) is not None:
            self._to(found, monitors)
        elif at.front != at.first and at.front == at.window:
            pass  # what came to the front is hers
        elif (now := self.desk.hers()) and now != hand and (found := self.desk.window(now)) is not None:
            self._to(found, monitors)
        elif front is not None and self.desk.window(at.window) is None:
            m = on(monitors, front.rect)
            at.window = front.handle if m is not None and key(m) == at.monitor else 0
        self._where(monitors)
        at.front_then = front.handle if front is not None else 0

    def brought(self, handle: int) -> None:
        with self._lock:
            self.at.brought = int(handle or 0)

    def window(self) -> int:
        """The window she works in while there is something to do; 0: none."""
        return self.at.window if self.at.working else 0

    def went_elsewhere(self, monitors: list[Monitor], monitor: int) -> bool:
        """Has what she just did shown itself on another monitor than this one?"""
        if len(monitors) <= 2 or not 0 < monitor < len(monitors):
            return False
        now = self.now(monitors)
        return now is not None and key(now) != key(monitors[monitor])

    # ------------------------------------------------------------------ the model goes there itself
    def go(self, number: int, monitors: list[Monitor]) -> Window | None:
        """She works on this monitor from now on. The window in front there, if there is one."""
        m = monitors[number]
        with self._lock:
            self.at.monitor, self.at.window, self.at.brought, self.at.ended = key(m), 0, 0, self.clock()
            self.at.told, self.at.came_from, self.at.unasked = key(m), None, 0
            try:
                there = next((w for w in self.desk.windows() if (o := on(monitors, w.rect)) is not None and key(o) == key(m)), None)
                self.at.window = there.handle if there is not None else 0
                front = self.desk.front()
                self.at.front_then = front.handle if front is not None else 0
                self._begin()
            except Exception:  # noqa: BLE001 - no list of windows: the monitor is enough
                self.at.working, there = True, None
        return there

    # ------------------------------------------------------------------ whose picture
    def took(self, picture: str | None, monitor: Monitor) -> None:
        if picture:
            self._pictures.append((hash(picture), key(monitor)))

    def of(self, picture: str, monitors: list[Monitor]) -> Monitor | None:
        """The monitor this picture was taken of, when it is still there."""
        found = next((m for h, m in reversed(self._pictures) if h == hash(picture)), None)
        return next((m for m in monitors[1:] if key(m) == found), None)

    # ------------------------------------------------------------------ in words
    def _went(self, monitors: list[Monitor]) -> list[str]:
        """Not only during this step: a program that takes its time comes up after the one that started it is over."""
        at = self.at
        was, at.told = at.told, at.monitor
        if at.monitor == was or was is None:
            window, at.unasked = self.desk.window(at.unasked), 0
            m = on(monitors, window.rect) if window is not None else None
            if window is None or m is None or key(m) == at.monitor:
                return []
            n = next(i for i, o in enumerate(monitors) if i and key(o) == key(m))
            name = f'"{shown(window)}"' if shown(window) else "A window"
            return [f"{name} came to the front on another screen of the user's meanwhile. You stay on screen {self._number(monitors)}. Only if "
                    f"it is what you wanted to open, call look with screen {n}."]
        n = self._number(monitors)
        window = self.desk.window(at.window)
        return [f"This went to another screen of the user's: you are on screen {n} ({side(monitors, n)}) now"
                + (f', in "{shown(window)}"' if window is not None and shown(window) else "")
                + ". The newest picture and every point from now on are of that screen."]

    def _number(self, monitors: list[Monitor]) -> int:
        return next((n for n, m in enumerate(monitors) if n and key(m) == self.at.monitor), 1)

    def about(self, monitors: list[Monitor]) -> str:
        """Where she is and what is on the other monitors ("" with one)."""
        if len(monitors) <= 2:
            return ""
        with self._lock:
            here = self.now(monitors)
            if here is None:
                return ""
            n = next(i for i, m in enumerate(monitors) if i and key(m) == key(here))
            self.at.told = key(here)
            try:
                windows, front = self.desk.windows(), self.desk.front()
            except Exception:  # noqa: BLE001
                windows, front = [], None
        out = [f"You are on screen {n} of {len(monitors) - 1} ({side(monitors, n)}): the pictures and your points are of that one."]
        for i, m in enumerate(monitors):
            if not i or i == n:
                continue
            titles = [f'"{t}"' + (" (the user is in it)" if front is not None and w.handle == front.handle else "")
                      for w in windows if (o := on(monitors, w.rect)) is not None and key(o) == key(m) and (t := shown(w))]
            out.append(f"On screen {i} ({side(monitors, i)}): {', '.join(titles[:TITLES]) or 'no open window'}.")
        return " ".join([*out, f"Stay on screen {n} unless what they ask for is on another one; then call look with screen first."])


def shown(window: Window) -> str:
    """Its title as the model may have it: not of an app the user keeps out of ALICE's pictures."""
    from alice.safety import privacy

    policy = privacy.current_policy()
    if policy.active:
        known = next((w for w in privacy.visible_windows() or [] if w.handle == window.handle), None)
        if known is None and policy.listed or known is not None and privacy.excluded_app(known, policy):
            return ""
    return " ".join(window.title.split())[:LENGTH].replace('"', "'")


def side(monitors: list[Monitor], n: int) -> str:
    """Where it stands: "left", "right, the main one", "above"."""
    rest = [m for i, m in enumerate(monitors) if i and i != n]
    m = monitors[n]
    x, y = m["left"] + m["width"] / 2, m["top"] + m["height"] / 2
    xs, ys = [o["left"] + o["width"] / 2 for o in rest], [o["top"] + o["height"] / 2 for o in rest]
    if max(abs(x - v) for v in xs) >= max(abs(y - v) for v in ys):
        where = "left" if all(x < v for v in xs) else "right" if all(x > v for v in xs) else "in the middle"
    else:
        where = "above" if all(y < v for v in ys) else "below" if all(y > v for v in ys) else "in the middle"
    return where + (", the main one" if m["left"] == 0 and m["top"] == 0 else "")


# ---------------------------------------------------------------------- the one there is
SCREENS = Screens()


def monitors() -> list[Monitor]:
    from alice.tools.computer import _dpi_aware
    from alice.tools.imaging import screen_capture

    _dpi_aware()
    with screen_capture() as sct:
        return [dict(m) for m in sct.monitors]


def several() -> bool:
    return SCREENS.desk.count() > 1


def asked(ctx: Any = None) -> None:
    """The user begins to ask for something."""
    if several():
        state = getattr(ctx, "state", None)
        try:
            SCREENS.asked(monitors(), isinstance(state, dict) and state.get("going_on") is not None)
        except Exception:  # noqa: BLE001 - no picture of the screen here
            pass


def place() -> tuple[int, int, int, int] | None:
    """Where on the desktop the monitor she works on is (left, top, width, height), with more than one."""
    return SCREENS.at.monitor if several() else None


def elsewhere(monitor: int) -> bool:
    try:
        return several() and SCREENS.went_elsewhere(monitors(), monitor)
    except Exception:  # noqa: BLE001
        return False


def about() -> str:
    try:
        return SCREENS.about(monitors()) if several() else ""
    except Exception:  # noqa: BLE001
        return ""


def step(tool: str, args: dict[str, Any], note: list[str]) -> Any:
    return SCREENS.step(tool, str(args.get("action") or ""), monitors, note)


PROMPT = """# More than one screen
The user has more than one screen. You see one of them, the one the job is on, and stay there: what comes up on another one is not
yours. With each request you are told which screen you are on and which windows are on the others. Is what they ask for on another
one ("öbür ekrandaki", "soldaki ekran", "the other screen", or a window you are told of there), call look with its number as
screen: you get its picture and work there until you go back the same way. A new window may open on the other screen; the
result says so, and you are there then. Never go to another screen to search for something that you can do here."""
