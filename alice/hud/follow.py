"""Drawings that stay on the thing they are about.

A circle is drawn on a button, and then the page is scrolled, the window dragged or another window comes in front: a circle
left where it was now points at something else, which is worse than none. `Follower` looks at what is under each drawing
while there are any:

- on Windows the control under a drawing is found by UI Automation. The drawing takes the control's own box, so a model's
  box that is a few pixels off still ends up on the button, and it moves along with the control. A control that is scrolled
  away, closed or covered takes its drawing with it;
- when the model says what the thing is called, the control that lies there must have that name. If it has another one, the
  thing with the name is looked for (alice/tools/named.py): the tab next door is as good a fit for a box as the right one;
- where there is no such control (a picture, a game, a canvas) the drawing moves with its window, and is taken off when what
  is under it changes. A place that never rests (a video) is left alone: there only the window and the time count;
- drawings made together stay together: a note or an arrow's tail in an empty place goes where the control goes.

It runs on a thread of its own and only while something is drawn. Nothing waits for it but the drawing itself, for as long
as `SNAP_WAIT` at the most.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

Rect = tuple[float, float, float, float]  # left, top, right, bottom in pixels of the desktop

EVERY = 0.08  # s between two looks
SNAP_WAIT = 0.35  # s: a program whose controls can't be read in this time gets the box as it was given
NAME_WAIT = 1.5  # s: the same while a thing is looked for by its name. Later than at once is better than at the wrong thing
FIT = 0.38  # how much of the given box and the control's box must be shared for the control to be the thing meant
HIDDEN = 2  # looks in a row after it moved: the control is no longer to be seen where it says it is
COVERED = 3  # looks in a row: a tooltip that flashes by covers nothing
CHANGED = 14.0  # 0-255: a mean difference above this is another thing in that place
PATCH = 40  # px: a place is compared at this size


def overlap(a: Rect, b: Rect) -> float:
    """Shared area over the area of both together: 1 = the same box."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    both = w * h
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


@dataclass
class Mark:
    """One drawing, and what it is about."""

    key: str
    rect: Rect
    until: float
    group: int = 0
    snap: bool = True  # is there a thing under it? A note stands in an empty place
    want: str = ""  # what the thing is called, as the model reads it
    screen: Rect | None = None  # the monitor the model was shown
    control: Any = None
    name: str = ""
    sure: bool = False  # it has the name that was given
    far: list[tuple[str, Rect]] = field(default_factory=list)  # not there, but these have the name
    drawn: Rect | None = None  # where it was drawn, until the next look: the control may have been found after that
    at: Rect | None = None  # the control's box, or the window's
    window: int = 0
    patch: Any = None
    checked: int = 0
    covered: int = 0
    loose: bool = False  # it moved, and has not been seen in its new place yet
    hidden: int = 0
    restless: bool = False


@dataclass
class Eyes:
    """How the desktop is asked; tests put their own here. Each may return None: it can't be known on this computer."""

    control: Callable[[Rect], tuple[Any, str, Rect] | None] = lambda r: None  # the control that fits a box
    named: Callable[[Rect, str, Rect | None], Any] = lambda r, n, s: None  # alice.tools.named.Found: what has this name
    box: Callable[[Any], Rect | None] = lambda c: None  # where it is now; None = gone or scrolled away
    there: Callable[[Any, Rect], bool] = lambda c, r: True  # is the control what is to be seen in the middle of this box?
    window: Callable[[float, float], int] = lambda x, y: 0  # the window seen at a point
    window_box: Callable[[int], Rect | None] = lambda h: None
    patch: Callable[[Rect], Any] = lambda r: None  # a small picture of a place, without the HUD
    begin: Callable[[], None] = lambda: None  # on the follower's own thread


@dataclass
class _Ask:
    marks: list[Mark]
    done: threading.Event = field(default_factory=threading.Event)


class Follower:
    def __init__(self, send: Callable[[dict[str, Any]], Any], eyes: Eyes | None = None,
                 clock: Callable[[], float] = time.monotonic, thread: bool = True):
        self._send, self.clock = send, clock
        self.eyes = eyes if eyes is not None else desktop()
        self.marks: dict[str, Mark] = {}
        self._asks: queue.Queue[_Ask] = queue.Queue()
        self._lock = threading.Lock()
        self._running = False
        self._threaded = thread
        self._group = 0

    # -------------------------------------------------------------- what the drawing side calls
    def group(self) -> int:
        """A number for drawings that belong together."""
        with self._lock:
            self._group += 1
            return self._group

    def place(self, marks: list[Mark]) -> list[Mark]:
        """Before they are drawn: each mark's `rect` becomes the box of the control it is on, if there is one."""
        ask = _Ask(marks)
        if not self._threaded:
            self._take(ask)
            return marks
        with self._lock:
            self._asks.put(ask)
            if not self._running:
                self._running = True
                threading.Thread(target=self._run, daemon=True, name="alice-ink").start()
        ask.done.wait(NAME_WAIT if any(m.want for m in marks) else SNAP_WAIT)
        return marks

    def forget(self, keys: list[str] | None = None) -> None:
        """These drawings are gone (None: all)."""
        with self._lock:
            for key in list(self.marks) if keys is None else keys:
                self.marks.pop(key, None)

    @property
    def any(self) -> bool:
        """Is something ALICE drew on the screen now?"""
        now = self.clock()
        with self._lock:
            return any(m.until > now for m in self.marks.values())

    # -------------------------------------------------------------- the thread
    def _run(self) -> None:
        self.eyes.begin()
        while True:
            try:
                self._take(self._asks.get(timeout=EVERY))
                continue
            except queue.Empty:
                pass  # nothing new was asked: look at what is marked
            try:
                self.look()
            except Exception:  # noqa: BLE001 - one bad look: the drawing still ends with its time
                pass
            with self._lock:
                if not self.marks and self._asks.empty():
                    self._running = False
                    return

    def _take(self, ask: _Ask) -> None:
        for m in ask.marks:
            try:
                self._find(m)
            except Exception:  # noqa: BLE001 - not known: it is drawn where it was asked for
                m.control = m.at = None
        with self._lock:
            for m in ask.marks:
                self.marks[m.key] = m
        ask.done.set()

    def _find(self, m: Mark) -> None:
        cx, cy = (m.rect[0] + m.rect[2]) / 2, (m.rect[1] + m.rect[3]) / 2
        m.window = self.eyes.window(cx, cy)
        got = self.eyes.control(m.rect) if m.snap else None
        if m.want:
            got = self._by_name(m, got)
        if got is not None:
            m.control, m.name, m.at = got
            m.rect = m.at
            return
        m.at = self.eyes.window_box(m.window) if m.window else None
        m.patch = self.eyes.patch(m.rect)

    def _by_name(self, m: Mark, got: tuple[Any, str, Rect] | None) -> tuple[Any, str, Rect] | None:
        """The control with the name the model gave; `got`, what lies at its box, when no other has it."""
        from alice.tools.named import called

        if got is not None and called(m.want, got[1]):
            m.sure = True
            return got
        found = self.eyes.named(m.rect, m.want, m.screen)
        if found is None:
            return got
        one = found.near or (found.far[0] if len(found.far) == 1 else None)
        if one is not None:
            m.sure = True
            return one.el, one.name[:80], one.rect
        m.far = [(t.name[:80], t.rect) for t in found.far]
        return got

    # -------------------------------------------------------------- one look at all of them
    def look(self) -> None:
        now = self.clock()
        with self._lock:
            for key in [k for k, m in self.marks.items() if m.until <= now]:
                del self.marks[key]
            marks = list(self.marks.values())
        led = {m.group for m in marks if m.control is not None and m.group}
        moves: dict[int, tuple[float, float]] = {}
        gone: list[Mark] = []
        for m in marks:
            if m.drawn is not None:  # found only after it was drawn: it goes there now
                by = tuple((m.rect[i] + m.rect[i + 2] - m.drawn[i] - m.drawn[i + 2]) / 2 for i in (0, 1))
                m.drawn = None
                if m.control is not None and max(map(abs, by)) >= 1:
                    self._send({"kind": "move", "id": m.key, "dx": by[0], "dy": by[1]})
        for m in marks:
            if m.control is not None:
                by = self._control_moved(m)
                if by is None:
                    gone.append(m)
                elif by != (0, 0):
                    self._shift(m, by)
                    moves.setdefault(m.group, by)
        for m in marks:
            if m.control is None and m.group in led:  # it goes with the control it was drawn with
                if any(g.group == m.group for g in gone) and not any(
                        o.group == m.group and o.control is not None and o not in gone for o in marks):
                    gone.append(m)
                elif m.group in moves:
                    self._shift(m, moves[m.group])
            elif m.control is None:
                by = self._place_moved(m)
                if by is None:
                    gone.append(m)
                elif by != (0, 0):
                    self._shift(m, by)
        for m in gone:
            self._send({"kind": "clear", "id": m.key})
        self.forget([m.key for m in gone])

    def _shift(self, m: Mark, by: tuple[float, float]) -> None:
        m.rect = (m.rect[0] + by[0], m.rect[1] + by[1], m.rect[2] + by[0], m.rect[3] + by[1])
        self._send({"kind": "move", "id": m.key, "dx": by[0], "dy": by[1]})

    def _seen(self, m: Mark) -> bool:
        """Is the window it was drawn on still the one to be seen there?"""
        if not m.window:
            return True
        top = self.eyes.window((m.rect[0] + m.rect[2]) / 2, (m.rect[1] + m.rect[3]) / 2)
        m.covered = 0 if not top or top == m.window else m.covered + 1
        return m.covered < COVERED

    def _control_moved(self, m: Mark) -> tuple[float, float] | None:
        """How far its control went since the last look; None: it is not there any more."""
        box = self.eyes.box(m.control)
        if box is None or m.at is None:
            return None
        w, h = m.at[2] - m.at[0], m.at[3] - m.at[1]
        if abs((box[2] - box[0]) - w) > max(24, 0.5 * w) or abs((box[3] - box[1]) - h) > max(24, 0.5 * h):
            return None  # the same name for something else now
        by = (box[0] - m.at[0], box[1] - m.at[1])
        m.at = box
        moved = by if abs(by[0]) >= 1 or abs(by[1]) >= 1 else (0, 0)
        if moved == (0, 0) and not self._seen(m):
            return None
        # Many programs never say that a control was scrolled out of its list, only that its box is somewhere else now.
        m.loose = m.loose or moved != (0, 0)
        if m.loose:
            if self.eyes.there(m.control, box):
                m.hidden, m.loose = 0, moved != (0, 0)
            else:
                m.hidden += 1
                if m.hidden >= HIDDEN:
                    return None
        return moved

    def _place_moved(self, m: Mark) -> tuple[float, float] | None:
        box = self.eyes.window_box(m.window) if m.window else None
        if m.at is not None:
            if box is None:
                return None  # closed or minimised
            by = (box[0] - m.at[0], box[1] - m.at[1])
            m.at = box
            if by != (0, 0):
                m.patch, m.checked = None, 0  # compared again from where it is now
                return by
        if not self._seen(m):
            return None
        if m.restless:
            return 0, 0
        new = self.eyes.patch(m.rect)
        old, m.checked = m.patch, m.checked + 1
        if new is None or old is None:
            m.patch = new
            return 0, 0
        if difference(old, new) <= CHANGED:
            return 0, 0
        if m.checked == 1:  # another picture right after the first: it moves by itself
            m.restless = True
            return 0, 0
        return None


def difference(a: Any, b: Any) -> float:
    from PIL import ImageChops, ImageStat

    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


# ------------------------------------------------------------------ the real desktop
def _patch(r: Rect) -> Any:
    """The place under a drawing, small and grey. Not kept anywhere, and apps the user hid from ALICE are black in it."""
    from PIL import Image

    from alice.tools.imaging import screen_capture

    try:
        with screen_capture() as sct:
            left, top = max(r[0], sct.monitors[0]["left"]), max(r[1], sct.monitors[0]["top"])
            w, h = round(r[2] - left), round(r[3] - top)
            if w < 4 or h < 4:
                return None
            raw = sct.grab({"left": round(left), "top": round(top), "width": w, "height": h})
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").convert("L").resize((PATCH, PATCH), Image.BOX)
    except Exception:  # noqa: BLE001 - no capture here: the window and the time still end the drawing
        return None


def desktop() -> Eyes:
    if sys.platform != "win32":
        return Eyes(patch=_patch)
    import ctypes

    if getattr(ctypes, "windll", None) is None:  # a test that only says it is Windows
        return Eyes(patch=_patch)
    return _Windows().eyes()


class _Windows:
    """UI Automation and the window list. Everything but the constructor runs on the follower's thread, where COM is set up."""

    UP = 3  # how many parents of the control at the point may be the thing meant (a label inside its button)

    def __init__(self) -> None:
        self.uia: Any = None
        self.walker: Any = None
        self.point: Any = None

    def eyes(self) -> Eyes:
        return Eyes(self.control, self.named, self.box, self.there, self.window, self.window_box, _patch, self.begin)

    def begin(self) -> None:
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            from alice import uia
            from alice.tools.computer import _dpi_aware

            _dpi_aware()
            uia.made()
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as api  # type: ignore[import-not-found]

            self.uia = comtypes.client.CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
            self.walker, self.point = self.uia.ControlViewWalker, api.tagPOINT
        except Exception:  # noqa: BLE001 - no UI Automation: drawings go with their window
            self.uia = None

    @staticmethod
    def _rect(el: Any) -> Rect | None:
        r = el.CurrentBoundingRectangle
        out = (float(r.left), float(r.top), float(r.right), float(r.bottom))
        return out if out[2] - out[0] >= 2 and out[3] - out[1] >= 2 else None

    def control(self, rect: Rect) -> tuple[Any, str, Rect] | None:
        if self.uia is None:
            return None
        el = self.uia.ElementFromPoint(self.point(round((rect[0] + rect[2]) / 2), round((rect[1] + rect[3]) / 2)))
        best: tuple[float, Any, Rect] | None = None
        for _step in range(self.UP + 1):
            if not el:
                break
            box = self._rect(el)
            if box is not None:
                fit = overlap(rect, box)
                if fit >= FIT and (best is None or fit > best[0]):
                    best = (fit, el, box)
            el = self.walker.GetParentElement(el)
        if best is None:
            return None
        return best[1], str(best[1].CurrentName or "")[:80], best[2]

    def named(self, rect: Rect, name: str, screen: Rect | None) -> Any:
        from alice.tools.named import Search

        return None if self.uia is None or screen is None else Search(self.uia, self.window)(rect, name, screen)

    def box(self, el: Any) -> Rect | None:
        try:
            return None if el.CurrentIsOffscreen else self._rect(el)
        except Exception:  # noqa: BLE001 - its window was closed
            return None

    def there(self, el: Any, rect: Rect) -> bool:
        try:
            top = self.uia.ElementFromPoint(self.point(round((rect[0] + rect[2]) / 2), round((rect[1] + rect[3]) / 2)))
            for _step in range(self.UP + 1):
                if not top:
                    return False
                if self.uia.CompareElements(el, top):
                    return True
                top = self.walker.GetParentElement(top)
            return False
        except Exception:  # noqa: BLE001 - it can't be asked now: `box` says when the control is gone
            return True

    def window(self, x: float, y: float) -> int:
        """The HUD's own windows let the mouse through, so they are never the answer."""
        import ctypes
        import ctypes.wintypes as wintypes

        u = ctypes.windll.user32
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
        u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        h = u.WindowFromPoint(wintypes.POINT(round(x), round(y)))
        return int(u.GetAncestor(h, 2) or 0) if h else 0  # GA_ROOT

    def window_box(self, h: int) -> Rect | None:
        import ctypes
        import ctypes.wintypes as wintypes

        u, r = ctypes.windll.user32, wintypes.RECT()
        if not u.IsWindowVisible(wintypes.HWND(h)) or u.IsIconic(wintypes.HWND(h)) or not u.GetWindowRect(wintypes.HWND(h), ctypes.byref(r)):
            return None
        return float(r.left), float(r.top), float(r.right), float(r.bottom)
