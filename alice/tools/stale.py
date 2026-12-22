"""Is the screen still the one a step was chosen on, at the place where the step will land?

A live model points at what it saw. Between the picture and the click a page finishes loading, a message slides in, the user
scrolls, and the click lands on something else. The same goes for the later steps of one call: they were chosen before the
first of them changed anything.

`Seen` keeps the last pictures that went to the model and knows which of them its answer was made from: the newest one when
it was asked, not the newest one of all. `Check` compares the small part of the screen round a point with that picture right
before the input goes out. Only what makes the point land on another thing counts:

- a thing that got lighter, darker or a frame (the pointer is on it) is still that thing, and so is one with a caret in it;
- a plain area that is still plain has nothing to hit wrongly: paint under a drawing may change its colour;
- what ALICE did there herself is no surprise: her own line, the card she dropped;
- what moves by itself, a video, an advert, was moving before she chose it.

Another window at the point is told by Windows, whatever the pixels say. Everything here only reads.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any, Iterable

from alice.reflex.close_up import Region

Rect = tuple[int, int, int, int]  # pixels of the desktop: left, top, right, bottom

PATCH = 36  # px each way round the point
LEAST = 11  # px each way in a picture that was made smaller
PIXEL = 30  # 0-255: a pixel is another one; below it lies what JPEG does to a picture
SHARE = 0.12  # of the patch: a caret, a badge or a clock is less
ALIKE = 0.7  # how much the two patches have the same shapes, 0-1, for it to be the same thing in other colours
PLAIN = 6.0  # 0-255: the spread of the grey values of an area with nothing in it
OWN = 40  # px round her own input that she has changed herself
APART = 0.08  # s between two looks at a place that may be moving by itself
KEEP = 6  # pictures
FORGET = 12.0  # s: what moved before that says nothing about now
TWICE = 8.0  # s: a place that was refused is not refused again


class Seen:
    """The pictures of the whole screen a live model got, and when it was asked."""

    def __init__(self) -> None:
        self._pictures: deque[tuple[float, str]] = deque(maxlen=KEEP)
        self.asked_at = 0.0
        self.own: deque[tuple[float, Rect]] = deque(maxlen=200)  # where she clicked and drew
        self.other = 0.0  # when another tool of hers did something on the screen
        self.front = 0  # the window in front when it was asked
        self.refused: tuple[float, int, int] | None = None
        self._open: dict[int, Any] = {}

    def picture(self, jpeg: str | None) -> None:
        """One has gone out."""
        if jpeg:
            self._pictures.append((time.monotonic(), jpeg))

    def ask(self) -> None:
        """The user has finished speaking, or a result went back: what comes next is chosen from the pictures up to now."""
        self.asked_at = time.monotonic()
        self.front = front_window()

    def acted(self) -> None:
        """Another tool did something on the computer: nothing older says how the screen should look."""
        self.other = time.monotonic()

    def base(self) -> tuple[float, str] | None:
        """The picture the running answer was made from; None when there is none or ALICE has changed the screen since."""
        rows = [r for r in list(self._pictures) if r[0] <= self.asked_at]
        return rows[-1] if rows and rows[-1][0] > self.other else None

    def before(self, at: float) -> list[tuple[float, str]]:
        return [r for r in list(self._pictures) if at - FORGET <= r[0] < at]

    def opened(self, row: tuple[float, str]) -> Any:
        """The picture, grey. Kept: several points are looked up in one."""
        key = hash(row)
        if key not in self._open:
            import base64
            import io

            from PIL import Image

            self._open = {key: Image.open(io.BytesIO(base64.b64decode(row[1]))).convert("L"),
                          **dict(list(self._open.items())[-3:])}
        return self._open[key]


def seen_by(ctx: Any) -> Seen | None:
    found = (getattr(ctx, "state", None) or {}).get("seen_screen")
    return found if isinstance(found, Seen) else None


def front_window() -> int:
    """The window with the keyboard, 0 where it can't be told or it is ALICE's own."""
    from alice.modes import drive

    found = drive._window_at(None)
    return 0 if found is None or drive._alices_window() is True else found[0]


def window_under(x: int, y: int) -> int:
    from alice.modes import drive

    found = drive._window_at((x, y))
    return 0 if found is None or drive._alices_window((x, y)) is True else found[0]


# ------------------------------------------------------------------ two pictures of one place
def patch(img: Any, screen: Region, x: int, y: int) -> Any:
    """The part of a picture of the whole screen round this point."""
    k = img.width / screen.width
    r = max(LEAST, round(PATCH * k))
    cx, cy = round((x - screen.left) * k), round((y - screen.top) * k)
    cx, cy = min(max(cx, r), img.width - r), min(max(cy, r), img.height - r)
    return img.crop((cx - r, cy - r, cx + r, cy + r))


def now_there(screen: Region, x: int, y: int, size: tuple[int, int] | None = None) -> Any:
    """The same part of the screen as it is now, grey, as large as `size`."""
    from alice.reflex.close_up import capture

    left = min(max(x - PATCH, screen.left), screen.left + screen.width - 2 * PATCH)
    top = min(max(y - PATCH, screen.top), screen.top + screen.height - 2 * PATCH)
    img = capture(Region(left, top, 2 * PATCH, 2 * PATCH)).convert("L")
    return img if size is None or img.size == size else img.resize(size)


def same(a: Any, b: Any) -> bool:
    """Is it the same thing in both?"""
    from PIL import ImageChops, ImageStat

    if a.size != b.size:
        b = b.resize(a.size)
    n = a.width * a.height
    if sum(ImageChops.difference(a, b).histogram()[PIXEL + 1:]) < SHARE * n:
        return True
    sa, sb = ImageStat.Stat(a), ImageStat.Stat(b)
    da, db = sa.stddev[0], sb.stddev[0]
    if da < PLAIN or db < PLAIN:
        return da < PLAIN and db < PLAIN
    together = sum(p * q for p, q in zip(a.tobytes(), b.tobytes())) / n - sa.mean[0] * sb.mean[0]
    return abs(together) / (da * db) >= ALIKE  # also when dark and light have changed places


def _within(rects: Iterable[Rect], x: int, y: int) -> bool:
    return any(r[0] - OWN <= x <= r[2] + OWN and r[1] - OWN <= y <= r[3] + OWN for r in rects)


# ------------------------------------------------------------------ the check
WINDOW, LOOKS = "another window", "something else"


class Check:
    """For one call of `hands` or `reflex`."""

    def __init__(self, ctx: Any, screen: Region, start: Any = None):
        """`start`: a grey picture of the whole screen from the beginning of the call, for a model whose pictures are not known."""
        self.screen, self.seen = screen, seen_by(ctx)
        self.base = self.seen.base() if self.seen is not None else None
        self.start = start
        self.own: list[Rect] = []
        self.windows: dict[tuple[int, int], int] = {}
        self.began = time.monotonic()
        self.keyed = False  # she has pressed or clicked something in this call: another window in front may be her doing

    def expect(self, points: Iterable[tuple[int, int]]) -> None:
        """Which windows these points are on, before the first step."""
        for p in points:
            self.windows.setdefault(p, window_under(*p))

    def did(self, points: list[tuple[int, int]]) -> None:
        """She has clicked, dragged or drawn there."""
        self.keyed = True
        if not points:
            return
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        rect = (min(xs), min(ys), max(xs), max(ys))
        self.own.append(rect)
        if self.seen is not None:
            self.seen.own.append((time.monotonic(), rect))

    def _own(self, since: float) -> list[Rect]:
        older = [r for t, r in list(self.seen.own) if t > since] if self.seen is not None else []
        return self.own + older

    def _picture(self) -> tuple[Any, float]:
        if self.base is not None and self.seen is not None:
            return self.seen.opened(self.base), self.base[0]
        return self.start, self.began

    def landing(self, x: int, y: int) -> str:
        """"" = go. Else what is wrong with this place."""
        was = self.windows.get((x, y), 0)
        if was and (now := window_under(x, y)) and now != was:
            return self._once(x, y, WINDOW)
        try:
            img, at = self._picture()
            if img is None or _within(self._own(at), x, y):
                return ""
            before = patch(img, self.screen, x, y)
            now_ = now_there(self.screen, x, y, before.size)
            if same(before, now_) or self._moves(x, y, now_, at):
                return ""
        except Exception:  # noqa: BLE001 - no picture of this place: the step is worth more than the check
            return ""
        return self._once(x, y, LOOKS)

    def _once(self, x: int, y: int, what: str) -> str:
        """The same place right after a refusal has been looked at again: it is meant."""
        if self.seen is not None:
            last, self.seen.refused = self.seen.refused, (time.monotonic(), x, y)
            if last is not None and time.monotonic() - last[0] < TWICE and max(abs(last[1] - x), abs(last[2] - y)) <= 2 * OWN:
                self.seen.refused = None
                return ""
        return what

    def _moves(self, x: int, y: int, now_: Any, at: float) -> bool:
        """Does this place change by itself?"""
        time.sleep(APART)
        if not same(now_, now_there(self.screen, x, y, now_.size)):
            return True
        if self.seen is None or self.base is None:
            return False
        rows = [*self.seen.before(at), self.base]
        old = [patch(self.seen.opened(r), self.screen, x, y) for r in rows]
        return sum(not same(a, b) for a, b in zip(old, old[1:])) >= 2

    def keyboard(self) -> str:
        """For keys and text: another window has come to the front since it was asked, and not by her."""
        if self.keyed or self.seen is None or self.base is None or not self.seen.front:
            return ""
        now = front_window()
        if not now or now == self.seen.front:
            return ""
        self.seen.front = now  # said once
        return WINDOW


def told(what: str, n: int, of: int) -> str:
    where = "where this would land" if of == 1 else f"where step {n} would land"
    what = f"another window is {where} now" if what == WINDOW else f"the screen has changed {where} since the picture you chose it from"
    return f"NOT RUN: {what}, so it was not sent. Choose from the newest picture."


FRONT = "NOT RUN: another window has come to the front since the picture you chose this from, and it has the keyboard. Nothing was " \
        "sent. Look at the newest picture; click the window you mean first, or give its title."
