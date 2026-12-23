"""Is the screen still the one a step was chosen on, at the place where the step will land?

A live model points at what it saw. Between the picture and the click a page finishes loading, a message slides in, the user
scrolls, and the click lands on something else. The same goes for the later steps of one call: they were chosen before the
first of them changed anything.

`Seen` keeps the last pictures that went to the model and knows which of them its answer was made from: the newest one when
it was asked, not the newest one of all. `Check` compares the small part of the screen round a point with that picture right
before the input goes out. Only what makes the point land on another thing counts:

- a thing that lit up under the pointer is still that thing, and so is one with a caret in it;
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
from alice.tools import moved

Rect = tuple[int, int, int, int]  # pixels of the desktop: left, top, right, bottom

PATCH = 36  # px each way round the point
LEAST = 11  # px each way in a picture that was made smaller
PIXEL = 30  # 0-255: a pixel is another one; below it lies what JPEG does to a picture
CARET = 3  # columns that changed: no more than a blinking caret
THICK, ACROSS, REST = 3, 0.4, 0.015  # a frame: thin lines over so much of the patch, and so little that changed beside them
FRESH = 0.12  # s: one picture of all places serves for so long
# Measured with drawn buttons, links, icons and lists, text of 11 to 18 px, in pictures of 0.42 to 1 of the screen's size, as JPEG:
ALIKE = 0.9  # the same thing has 0.94 to 1, another word on a button of the same size 0.45 to 0.88
LIT = 0.7  # of the fine lines, for a thing that lit up under the pointer; another word has less in 97 of 100
NEAR = 90  # px from the pointer
PLAIN = 6.0  # 0-255: the spread of the grey values of an area with nothing in it
SIDES, TALL = (36, 80, 150), 20  # px each way: what is looked at to tell a thing from its neighbours, first by itself, then with its row
ROW = 900  # px each way: the name of a row may be at its other end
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
Box = tuple[int, int, int, int]  # pixels of a picture


def around(img: Any, screen: Region, x: int, y: int) -> Box:
    """The part of a picture of the whole screen round this point."""
    k = img.width / screen.width
    r = max(LEAST, round(PATCH * k))
    cx, cy = round((x - screen.left) * k), round((y - screen.top) * k)
    cx, cy = min(max(cx, r), img.width - r), min(max(cy, r), img.height - r)
    return cx - r, cy - r, cx + r, cy + r


def now_there(screen: Region, img: Any, box: Box, capture: Any = None) -> Any:
    """The same part of the screen as it is now, made as small as in that picture. Exactly the same part: half a pixel beside it
    the letters of a word come out as other greys, and look like another word."""
    if capture is None:
        from alice.reflex.close_up import capture

    kx, ky = screen.width / img.width, screen.height / img.height
    x0, y0, x1, y1 = box[0] * kx, box[1] * ky, box[2] * kx, box[3] * ky
    left, top = int(x0), int(y0)
    w, h = min(screen.width, int(x1) + 1) - left, min(screen.height, int(y1) + 1) - top
    raw = capture(Region(screen.left + left, screen.top + top, w, h)).convert("L")
    m = raw.width / w  # macOS: points and pixels
    return raw.resize((box[2] - box[0], box[3] - box[1]), box=((x0 - left) * m, (y0 - top) * m, min(raw.width, (x1 - left) * m), min(raw.height, (y1 - top) * m)))


def likeness(a: Any, b: Any) -> float:
    """How much two pictures show the same shapes: 1 = the same, 0 = nothing in common."""
    p, q = a.tobytes(), b.tobytes()
    n = len(p)
    mp, mq = sum(p) / n, sum(q) / n
    vp, vq = sum(v * v for v in p) / n - mp * mp, sum(v * v for v in q) / n - mq * mq
    return 0.0 if vp <= 0 or vq <= 0 else (sum(v * w for v, w in zip(p, q)) / n - mp * mq) / (vp * vq) ** 0.5


def _fine(img: Any) -> Any:
    """Only the fine lines: a letter stays when the ground under it gets another colour."""
    from PIL import ImageChops, ImageFilter

    return ImageChops.subtract(img, img.filter(ImageFilter.GaussianBlur(2)), scale=1, offset=128)


def _columns(diff: Any) -> int:
    """In how many columns something changed: a caret has one or two."""
    raw, w = diff.tobytes(), diff.width
    return sum(sum(v > PIXEL for v in raw[x::w]) > 2 for x in range(w))


def _thin(lines: list[int]) -> bool:
    """At most two lines, each no thicker than THICK? A word is thicker."""
    groups = [i for i in lines if i - 1 not in lines]
    return len(groups) <= 2 and all(g + THICK not in lines for g in groups)


def _framed(diff: Any) -> bool:
    """Has only a frame changed: the ring round the field that has, or had, the keyboard?"""
    w, h = diff.size
    raw = [v > PIXEL for v in diff.tobytes()]
    rows = [y for y in range(h) if sum(raw[y * w:(y + 1) * w]) > ACROSS * w]
    cols = [x for x in range(w) if sum(raw[x::w]) > ACROSS * h]
    if not rows and not cols or not _thin(rows) or not _thin(cols):
        return False
    return sum(raw[y * w + x] for y in range(h) if y not in rows for x in range(w) if x not in cols) <= REST * w * h


def same(a: Any, b: Any, pointed_at: bool = False) -> bool:
    """Is it the same thing in both? `pointed_at`: the pointer is there now, so it may have lit up."""
    from PIL import ImageChops, ImageStat

    empty = [ImageStat.Stat(i).stddev[0] < PLAIN for i in (a, b)]
    if any(empty):
        return all(empty) or _columns(ImageChops.difference(a, b)) <= CARET
    if likeness(a, b) >= ALIKE:
        return True
    diff = ImageChops.difference(a, b)
    if _columns(diff) <= CARET or _framed(diff):
        return True
    return pointed_at and likeness(_fine(a), _fine(b)) >= LIT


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
        self._shot: tuple[float, Region, Any] | None = None
        self.keyed = False  # she has pressed or clicked something in this call: another window in front may be her doing

    def expect(self, points: Iterable[tuple[int, int]]) -> None:
        """Which windows these points are on, before the first step."""
        for p in points:
            self.windows.setdefault(p, window_under(*p))

    def now(self, picture: Any) -> None:
        """The screen as it is now is the one the next steps are meant for."""
        self.base, self.start, self.began, self.own, self.keyed = None, picture, time.monotonic(), [], True
        self.windows = {p: window_under(*p) for p in self.windows}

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
        # Windows' clock goes in steps of 16 ms: the same moment counts as after the picture
        older = [r for t, r in list(self.seen.own) if t >= since] if self.seen is not None else []
        return self.own + older

    def _picture(self) -> tuple[Any, float]:
        if self.base is not None and self.seen is not None:
            return self.seen.opened(self.base), self.base[0]
        return self.start, self.began

    def _capture(self, part: Region) -> Any:
        """This part of the screen, out of one picture of all the places this call goes to: what takes the time is to wait for
        the next frame of the screen, not its size."""
        from alice.reflex.close_up import capture

        def within(a: Region, b: Region) -> bool:
            return b.left <= a.left and b.top <= a.top and a.left + a.width <= b.left + b.width and a.top + a.height <= b.top + b.height

        if self._shot is None or time.monotonic() - self._shot[0] > FRESH or not within(part, self._shot[1]):
            xs, ys = [p[0] for p in self.windows], [p[1] for p in self.windows]
            s, r = self.screen, 2 * PATCH
            whole = part
            if len(self.windows) > 1:
                left, top = max(s.left, min(xs) - r), max(s.top, min(ys) - r)
                whole = Region(left, top, min(s.left + s.width, max(xs) + r) - left, min(s.top + s.height, max(ys) + r) - top)
            whole = whole if within(part, whole) else part
            self._shot = time.monotonic(), whole, capture(whole)
        _at, whole, img = self._shot
        k = img.width / whole.width
        left, top = round((part.left - whole.left) * k), round((part.top - whole.top) * k)
        return img.crop((left, top, left + round(part.width * k), top + round(part.height * k)))

    def went(self, x: int, y: int, now: Any = None) -> tuple[int, int] | str | None:
        """The thing chosen at this place, when what stands beside it says that it has moved (alice/tools/moved.py): where it is now,
        or LOOKS when it can't be told which one it is. None: go. `now`: a grey picture of the whole screen, if there is one."""
        try:
            img, at = self._picture()
            if img is None:
                return None
            s, k = self.screen, img.width / self.screen.width
            if now is not None:
                view = moved.View(now, img.width / now.width)
            else:
                part = self._round(x, y)
                shot = self._capture(part).convert("L")
                view = moved.View(shot, part.width * k / shot.width, (part.left - s.left) * k, (part.top - s.top) * k)
            skip = [(round((r[0] - OWN - s.left) * k), round((r[1] - OWN - s.top) * k), round((r[2] + OWN - s.left) * k), round((r[3] + OWN - s.top) * k))
                    for r in self._own(at)]
            to = moved.shift(img, view, round((x - s.left) * k), round((y - s.top) * k), k, skip, self._busy(at))
        except Exception:  # noqa: BLE001 - no picture of this place: the step is worth more than the check
            return None
        if isinstance(to, str):
            return self._once(x, y, LOOKS) or None
        if to is None:
            return None
        place = x + round(to[0] / k), y + round(to[1] / k)
        return place if s.holds(*place) else LOOKS

    def shows(self, x: int, y: int) -> bool:
        """Is there anything at this point in the picture that the call was made on, which could slide?"""
        try:
            img, _at = self._picture()
            s, k = self.screen, img.width / self.screen.width
            cx, cy, wide, tall = (x - s.left) * k, (y - s.top) * k, max(SIDES) * k, TALL * k
            return moved.anything(img.crop((max(0, round(cx - wide)), max(0, round(cy - tall)), min(img.width, round(cx + wide)), min(img.height, round(cy + tall)))))
        except Exception:  # noqa: BLE001 - no picture: nothing can be followed either
            return False

    def followed(self, x: int, y: int) -> tuple[int, int] | None:
        """For a later step of a call: where the thing at this point is now that her earlier ones have moved it; None: where it was,
        or nobody can say."""
        try:
            img, at = self._picture()
            if img is None or not (own := self._own(at)):
                return None
            if not _within(own, x, y):
                gone = self.went(x, y)
                return gone if isinstance(gone, tuple) else None
            s, k = self.screen, img.width / self.screen.width
            cx, cy, whole, to = round((x - s.left) * k), round((y - s.top) * k), None, None
            for wide in SIDES:  # the middle of a card may be empty: its name is beside the point
                box = (max(0, cx - round(wide * k)), max(0, cy - round(TALL * k)), min(img.width, cx + round(wide * k)), min(img.height, cy + round(TALL * k)))
                if whole is None:
                    whole = self._capture(s).convert("L").resize(img.size)
                to = moved.slid(img, whole, box, k)
                if isinstance(to, tuple):
                    break
        except Exception:  # noqa: BLE001 - no picture: it goes where it was meant to
            return None
        if to is None or isinstance(to, str) or max(map(abs, to)) <= moved.ASIDE:
            return None
        place = x + round(to[0] / k), y + round(to[1] / k)
        return place if s.holds(*place) else None

    def still(self, whole: Any, x: int, y: int) -> bool:
        """Has nothing slid here since this picture of the whole screen, taken a moment ago? Only the row of the point is looked at,
        so that it costs next to nothing: who may press it was asked in between, and a list doesn't wait for that."""
        try:
            s, k = self.screen, whole.width / self.screen.width
            cx, cy = (x - s.left) * k, (y - s.top) * k
            box = (max(0, round(cx - ROW * k)), max(0, round(cy - TALL * k)), min(whole.width, round(cx + ROW * k)), min(whole.height, round(cy + TALL * k)))
            self._shot = None
            from PIL import ImageChops

            # Both were taken from the screen itself, so what stands still is the same to the pixel; a row that lit up keeps its letters
            return _columns(ImageChops.difference(_fine(whole.crop(box)), _fine(now_there(s, whole, box)))) <= 3 * CARET
        except Exception:  # noqa: BLE001 - no picture: it goes
            return True

    def _busy(self, at: float) -> Any:
        """Which parts have changed in the pictures up to the one it was chosen on: a clock, a video."""
        def busy(box: Box) -> bool:
            if self.seen is None or self.base is None:
                return False
            old = [o.crop(box) for o in map(self.seen.opened, [*self.seen.before(at), self.base])]
            return sum(not same(a, b) for a, b in zip(old, old[1:]) if a.size == b.size) >= 2
        return busy

    def _round(self, x: int, y: int) -> Region:
        """What `went` looks at."""
        s = self.screen
        left, top = max(s.left, x - moved.WIDE), max(s.top, y - moved.HIGH)
        return Region(left, top, min(s.left + s.width, x + moved.WIDE) - left, min(s.top + s.height, y + moved.HIGH) - top)

    def landing(self, x: int, y: int, pixels: bool = True, click: bool = False) -> str:
        """"" = go. Else what is wrong with this place. `pixels`: also when it is the same window. `click`: also when what stands
        beside it has moved, and it only looks the same because every row has such a button."""
        was = self.windows.get((x, y), 0)
        if was and (now := window_under(x, y)) and now != was:
            return self._once(x, y, WINDOW)
        if not pixels:
            return ""
        try:
            img, at = self._picture()
            if img is None or _within(self._own(at), x, y):
                return ""
            if click:
                self._capture(self._round(x, y))  # one picture for both
            box = around(img, self.screen, x, y)
            now_ = now_there(self.screen, img, box, self._capture)
            if same(img.crop(box), now_, self._pointer_near(x, y)) or self._moves(x, y, img, now_, at):
                return LOOKS if click and self.went(x, y) is not None else ""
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

    @staticmethod
    def _pointer_near(x: int, y: int) -> bool:
        from alice.modes import own
        from alice.tools.computer import mouse_position

        return any(at is not None and max(abs(at[0] - x), abs(at[1] - y)) <= NEAR for at in (mouse_position(), own.place()))

    def _moves(self, x: int, y: int, img: Any, now_: Any, at: float) -> bool:
        """Does this place change by itself?"""
        time.sleep(APART)
        if not same(now_, now_there(self.screen, img, around(img, self.screen, x, y))):
            return True
        if self.seen is None or self.base is None:
            return False
        old = [o.crop(around(o, self.screen, x, y)) for o in map(self.seen.opened, [*self.seen.before(at), self.base])]
        return sum(not same(a, b.resize(a.size)) for a, b in zip(old, old[1:])) >= 2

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
