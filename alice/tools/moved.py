"""Has the thing a step points at moved since the picture it was chosen on, and where to?

Every row of a list has the same button. When a new row comes in above, another row's button stands where the right one was:
it looks the same and has the same name, so neither the few pixels under the point nor the name there tell the two apart
(#1755). What tells them apart is what stands beside them: the rest of the row, or in a grid of cards what is above.

`shift` compares that, from the point outwards, in the picture the step was chosen on and in the newest one:

- the nearest thing that is only once in the picture still stands where it stood: so does the row, unless something further along
  it has moved to where another one just like the thing pointed at stands now. Then the near one may belong to a column beside the
  list, and nobody can say (`LOST`). What stands in another window is not looked at;
- what is nearest stands somewhere else now, straight above or below or to the side, and the thing pointed at at the same
  distance from it: the row has moved by that much;
- it has changed places with what was there: the frame round a field goes to the next field, and then each looks like the other did.
  That counts only when nothing further along the row still stands, and nothing it would have slid over;
- it is nowhere: when the thing pointed at is not the only one of its kind, nobody can say which one is meant (`LOST`).

Pixels only, so it holds for every app. Where nothing beside the point has changed it is over after one comparison of each part.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Iterable

LOST = "lost"
Shift = tuple[int, int]  # pixels of the older picture: right, down
Box = tuple[int, int, int, int]

WIDE, HIGH = 900, 330  # px of the screen each way round the point: as far as it is looked, for the name of a row at its other end
PART = 48, 28  # px of the screen: one part of what stands beside the point, about a word
ROUND = 2, (-1, 1, -2, 2, -3, -4, -5)  # parts to each side, and up and down, of a card
MOST = 8  # parts that say something, at most, before it is given up
EDGE = 8  # px more round a cut piece, so that the blur at its sides is the same as in the whole
PLAIN = 1.2  # 0-255: what is left of an even area in `lines`, with JPEG's noise
SAME = 0.45  # `apart` of the same thing in two pictures. Measured with words of 15 px, pictures of 0.42 to 1 of the screen, as JPEG: 0.14
# where it stood, 0.43 where it has moved by half a pixel; the likeliest other word 0.46 in the smallest picture, else 0.54 and more
STANDS = 0.55  # the same for one that is looked at where it stood
ROUGH = 0.8  # the same for a place that is worth a closer look
PARTS = -0.66, -0.33, 0.0, 0.33, 0.66  # of a pixel
OTHER = 1.25  # so many times further off everything else has to be before a place counts as found
THERE = 0.35  # the same, of the ink alone
INK = 8  # 0-255 from an even area: a line
STRAIGHT = 0.3  # `apart` of a part and itself smeared along its lines: a border has 0, a word 0.43 in the smallest picture and up to 1.2
NEAR = 2  # px of the picture between two parts that have moved by the same


ASIDE = 3  # px of the picture: a thing that slides up stays in its column
FAR = 400  # px of the screen it may have slid
FLAT = 4.0  # 0-255: the spread of the grey values of a piece with nothing on it
FOUND, NEXT = 0.92, 0.88  # `likeness` of the thing itself, and of whatever is most like it


def anything(piece: Any) -> bool:
    """Is it more than an even area?"""
    from PIL import ImageStat

    return bool(ImageStat.Stat(piece.convert("L")).stddev[0] >= FLAT)


def slid(was: Any, now: Any, box: Box, k: float) -> Shift | str | None:
    """Where the thing in `box` of the older picture has slid, straight up or down or to the side, when it is there to be seen and there
    is only one of it. For the later steps of one call: the first one took a card out of a column, and the others closed up.
    `now`: the newest picture, as large as the older one. LOST: what is in the box doesn't tell it from others."""
    try:
        import numpy as np
    except ImportError:
        return None
    x0, y0, x1, y1 = box
    w, h, far = x1 - x0, y1 - y0, round(FAR * k)
    thing = np.asarray(was.crop(box), dtype="float32")
    thing = thing - thing.mean()
    size = float((thing * thing).sum()) ** 0.5
    if size < FLAT * (w * h) ** 0.5:
        return LOST

    def alike(img: Any) -> list[tuple[float, int, int]]:
        """How like it every place in its column and in its row is."""
        out = []
        for upright in (True, False):
            left, top = (x0 - ASIDE, y0 - far) if upright else (x0 - far, y0 - ASIDE)
            right, low = (x1 + ASIDE, y1 + far) if upright else (x1 + far, y1 + ASIDE)
            left, top, right, low = max(0, left), max(0, top), min(img.width, right), min(img.height, low)
            strip = np.asarray(img.crop((left, top, right, low)), dtype="float32")
            for i in range((strip.shape[1] - w if upright else strip.shape[0] - h) + 1):
                lane = strip[:, i:i + w] if upright else strip[i:i + h, :]
                rows = np.lib.stride_tricks.sliding_window_view(lane, (h, w)).reshape(-1, h * w)
                flat = rows - rows.mean(axis=1, keepdims=True)
                like = flat @ thing.reshape(-1) / (np.sqrt((flat * flat).sum(axis=1)) * size + 1e-3)
                for j in np.flatnonzero(like > NEXT):
                    out.append((float(like[j]), left + (i if upright else int(j)) - x0, top + (int(j) if upright else i) - y0))
        return out

    def beside(rows: list[tuple[float, int, int]], dx: int, dy: int) -> bool:
        return any(abs(r[1] - dx) > w // 3 or abs(r[2] - dy) > h // 3 for r in rows)

    if beside(alike(was), 0, 0):
        return LOST  # one of many: what it looks like doesn't tell which
    found = alike(now)
    best = max(found, default=(0.0, 0, 0))
    return (best[1], best[2]) if best[0] >= FOUND and not beside(found, best[1], best[2]) else None


def _strength(part: Any) -> float:
    from PIL import Image, ImageChops, ImageStat

    return float(ImageStat.Stat(ImageChops.difference(part, Image.new("L", part.size, 128))).mean[0])


def apart(a: Any, b: Any) -> float:
    """How different two parts of `lines` are: 0 = the same."""
    from PIL import ImageChops, ImageStat

    strong = (_strength(a) + _strength(b)) / 2
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0]) / strong if strong > 0 else 0.0


def _means(img: Any, across: int = 1, down: int = 0) -> Any:
    """The mean of each part, line by line; without `down` of each line of the picture."""
    from array import array

    from PIL import Image

    out = array("f")
    out.frombytes(img.convert("F").resize((across, down or img.height), Image.Resampling.BOX).tobytes())
    return out


def _along(part: Any, band: Any) -> list[float]:
    """`apart` of a part and every place in a band of its own width, from the top down."""
    from itertools import accumulate
    from operator import add

    from PIL import Image, ImageChops

    w, h = part.size
    n = band.height - h + 1
    if n < 1:
        return []
    off: Any = [0.0] * n
    for y in range(h):  # line by line against the whole band at once: a place at a time would be a thousand comparisons
        got = _means(ImageChops.difference(band, part.crop((0, y, w, y + 1)).resize((w, band.height))))
        off = list(map(add, off, got[y:y + n]))
    strong = [0.0, *accumulate(_means(ImageChops.difference(band, Image.new("L", band.size, 128))))]
    mine = _strength(part) * h
    return [off[i] * 2 / max(0.01, mine + strong[i + h] - strong[i]) for i in range(n)]


def _ink_left(a: Any, b: Any) -> float:
    """How different the second is where the first has something: lines that came with a row that lit up don't count."""
    from PIL import Image, ImageChops, ImageStat

    ink = ImageChops.difference(a, Image.new("L", a.size, 128))
    mask = ink.point([255 if v > INK else 0 for v in range(256)])
    strong = ImageStat.Stat(ink, mask)
    return float(ImageStat.Stat(ImageChops.difference(a, b), mask).mean[0]) / strong.mean[0] if strong.count[0] else 1.0


def _only_lines(part: Any) -> bool:
    """Is it a border? The end of a list moves down when rows come in below, and its last row stays where it is."""
    from PIL import Image, ImageChops

    across, down = (part.resize(size, Image.Resampling.BOX).resize(part.size) for size in ((1, part.height), (part.width, 1)))
    return apart(part, ImageChops.add(across, down, scale=1, offset=-128)) < STRAIGHT


class View:
    """A picture of the screen, or of a part of it, in the measure of the older one."""

    def __init__(self, img: Any, k: float = 1.0, left: float = 0.0, top: float = 0.0):
        """`k`: pixels of the older picture per pixel of this one; its corner is at `left`, `top` of the older one."""
        self.img, self.k, self.left, self.top = img, k, left, top
        self.box = math.ceil(left - 0.01), math.ceil(top - 0.01), int(left + img.width * k + 0.01), int(top + img.height * k + 0.01)

    def lines(self, box: Box, dx: float = 0.0, dy: float = 0.0) -> Any:
        """This part, only the writing and the edges: a row that lights up under the pointer keeps them. `dx`, `dy`: a part of a pixel
        further, for in the smaller older picture a row moves by thirds and halves of one, and its letters come out as other greys."""
        from PIL import ImageChops, ImageFilter

        mine = self.box
        left, top, right, bottom = max(mine[0], box[0] - EDGE), max(mine[1], box[1] - EDGE), min(mine[2], box[2] + EDGE), min(mine[3], box[3] + EDGE)
        if self.k == 1 and not self.left and not self.top:
            cut = self.img.crop((left, top, right, bottom))
        else:
            x0, y0, x1, y1 = [(v + d - o) / self.k for v, d, o in ((left, dx, self.left), (top, dy, self.top), (right, dx, self.left), (bottom, dy, self.top))]
            cut = self.img.resize((right - left, bottom - top), box=(max(0, x0), max(0, y0), min(self.img.width, x1), min(self.img.height, y1)))
        out = ImageChops.subtract(cut.filter(ImageFilter.GaussianBlur(0.8)), cut.filter(ImageFilter.BoxBlur(3)), scale=1, offset=128)
        return out.crop((box[0] - left, box[1] - top, box[2] - left, box[3] - top))


class _Pair:
    def __init__(self, was: View, now: View, reach: Box):
        self.was, self.now, self.reach = was, now, reach
        self._bands: dict[tuple[bool, bool, int], Any] = {}

    def _band(self, new: bool, box: Box, down: bool) -> Any:
        """The whole column, or the whole row (turned, so that it is a column too), this part stands in."""
        from PIL import Image

        key = (new, down, box[0] if down else box[1])
        if key not in self._bands:
            left, top, right, bottom = self.reach
            whole = (self.now if new else self.was).lines((box[0], top, box[2], bottom) if down else (left, box[1], right, box[3]))
            self._bands[key] = whole if down else whole.transpose(Image.Transpose.TRANSPOSE)
        return self._bands[key]

    def _found(self, box: Box, new: bool, down: bool) -> list[tuple[float, Shift]]:
        """(how different, shift) of every place straight up and down, or to the sides, in the newer picture or the older one itself."""
        from PIL import Image

        mine = self.was.lines(box)
        if down:
            return [(s, (0, i + self.reach[1] - box[1])) for i, s in enumerate(_along(mine, self._band(new, box, True)))]
        return [(s, (i + self.reach[0] - box[0], 0))
                for i, s in enumerate(_along(mine.transpose(Image.Transpose.TRANSPOSE), self._band(new, box, False)))]

    def only_one(self, box: Box) -> bool:
        """Is there nothing else in the older picture that looks like this part of it?"""
        if _only_lines(self.was.lines(box)):
            return False
        return not any(score <= SAME and max(map(abs, to)) > NEAR for down in (True, False) for score, to in self._found(box, False, down))

    def has_twin(self, box: Box) -> bool:
        """Does something else in the older picture look like this? What it goes on as without a break is the thing itself: each part
        of a long empty field looks like the part beside it."""
        for down in (True, False):
            found = self._found(box, False, down)
            here = next((i for i, (_score, to) in enumerate(found) if not any(to)), None)
            if here is None:
                continue
            first = last = here
            while first > 0 and found[first - 1][0] <= SAME:
                first -= 1
            while last + 1 < len(found) and found[last + 1][0] <= SAME:
                last += 1
            if any(score <= SAME for score, _to in [*found[:first], *found[last + 1:]]):
                return True
        return False

    def gone_to(self, box: Box) -> Shift | None:
        w, h = box[2] - box[0], box[3] - box[1]
        best: list[tuple[float, Shift]] = []
        for score, to in sorted(self._found(box, True, True) + self._found(box, True, False)):
            if len(best) == 3 or score > ROUGH:
                break
            if not any(abs(to[0] - b[0]) < w // 2 and abs(to[1] - b[1]) < h // 2 for _s, b in best):
                best.append((score, to))
        found = sorted((self.closely(box, to), to) for _s, to in best)
        return found[0][1] if found and found[0][0] <= SAME and (len(found) == 1 or found[1][0] >= found[0][0] * OTHER) else None

    def exchanged(self, box: Box, to: Shift) -> bool:
        """This part looks like that place now: does what was there look like this one's place now?"""
        there = box[0] + to[0], box[1] + to[1], box[2] + to[0], box[3] + to[1]
        return self.closely(there, (-to[0], -to[1])) <= SAME

    def closely(self, box: Box, to: Shift) -> float:
        """How different this part is from that place in the newer picture, a pixel more or less."""
        mine, b = self.was.lines(box), (box[0] + to[0], box[1] + to[1], box[2] + to[0], box[3] + to[1])
        r = self.reach
        if b[0] < r[0] or b[1] < r[1] or b[2] > r[2] or b[3] > r[3]:
            return 9.0
        return min(apart(mine, self.now.lines(b, d if to[0] else 0.0, 0.0 if to[0] else d)) for d in PARTS)


def one_of_many(img: Any, x: int, y: int, k: float) -> bool:
    """Do others in this grey picture look like the thing at this point: the button that every row has?"""
    w, h = max(12, round(PART[0] * k)), max(9, round(PART[1] * k))
    box = x - w // 2, y - h // 2, x - w // 2 + w, y - h // 2 + h
    reach = max(0, x - round(WIDE * k)), max(0, y - round(HIGH * k)), min(img.width, x + round(WIDE * k)), min(img.height, y + round(HIGH * k))
    if box[0] < reach[0] or box[1] < reach[1] or box[2] > reach[2] or box[3] > reach[3]:
        return False
    view = View(img)
    mine = view.lines(box)
    return _strength(mine) >= PLAIN and not _only_lines(mine) and _Pair(view, view, reach).has_twin(box)


def shift(was: Any, now: View, x: int, y: int, k: float, skip: Iterable[Box] = (), busy: Callable[[Box], bool] | None = None,
          within: Box | None = None, foreign: Callable[[Box], bool] | None = None, itself_too: bool = True) -> Shift | str | None:
    """`was`: the grey picture of the whole screen the step was chosen on; `now`: the screen round the point right before the step.
    (x, y): the point, `skip`: what ALICE has changed herself, both in pixels of `was`, as the answer is; `k`: its pixels per pixel of
    the screen; `busy`: does this part change all the time? `within`: the window it is in, `foreign`: does another one lie over this part of it? `itself_too`: the thing pointed at
    has to be there as well, and not only what stands beside it. None: it is where it was. (dx, dy): it has moved by that. LOST: it isn't there, and others look like it."""
    from PIL import Image, ImageChops

    old, new = View(was), now
    w, h = max(12, round(PART[0] * k)), max(9, round(PART[1] * k))
    see = now.box
    reach = (max(0, see[0], x - round(WIDE * k)), max(0, see[1], y - round(HIGH * k)),
             min(was.width, see[2], x + round(WIDE * k)), min(was.height, see[3], y + round(HIGH * k)))
    if within is not None and within[0] <= x < within[2] and within[1] <= y < within[3]:
        reach = max(reach[0], within[0]), max(reach[1], within[1]), min(reach[2], within[2]), min(reach[3], within[3])

    def box(i: int, j: int) -> Box | None:
        left, top = x - w // 2 + i * w, y - h // 2 + j * h
        whole = left >= reach[0] and top >= reach[1] and left + w <= reach[2] and top + h <= reach[3]
        return (left, top, left + w, top + h) if whole else None

    itself = box(0, 0)
    if itself is None:
        return None
    far = round(WIDE / PART[0])
    row = [(i, 0) for n in range(1, far + 1) for i in (-n, n)]
    card = sorted(((i, j) for i in range(-ROUND[0], ROUND[0] + 1) for j in ROUND[1]), key=lambda p: (abs(p[0]) + abs(p[1]), p[1]))
    stays: dict[Box, bool] = {}
    for places in (row, card):
        some = [b for p in places if (b := box(*p)) is not None
                and not any(s[0] < b[2] and b[0] < s[2] and s[1] < b[3] and b[1] < s[3] for s in skip)]
        if not some:
            continue
        left, top = min(b[0] for b in some), min(b[1] for b in some)
        whole = left, top, max(b[2] for b in some), max(b[3] for b in some)
        a, c = old.lines(whole), new.lines(whole)
        across, down = (whole[2] - left) // w, (whole[3] - top) // h
        even = Image.new("L", a.size, 128)
        strong, now_strong, off = (_means(ImageChops.difference(*two), across, down) for two in ((a, even), (c, even), (a, c)))
        for b in some:
            n = (b[1] - top) // h * across + (b[0] - left) // w
            if strong[n] >= PLAIN:
                stays[b] = off[n] * 2 / (strong[n] + now_strong[n]) <= STANDS
    if all(stays.values()):
        return None
    pair, lost, votes, n = _Pair(old, new, reach), False, [], 0
    traded: Shift | None = None
    aside: list[Box] = []  # what stands further along the row than what is gone
    sure = here = doubt = False
    mine = old.lines(itself)
    # An empty field has only its own edges round the point, and the upper one looks like the lower one: nothing there is one of many
    middle = mine.crop((w // 4, h // 4, w - w // 4, h - h // 4))
    written = _strength(middle) >= PLAIN and not _only_lines(mine)

    def like_it(to: Shift) -> bool:
        """Does the thing pointed at stand there as well, for all that can be seen of it?"""
        return not itself_too or _strength(mine) >= PLAIN and pair.closely(itself, to) <= SAME

    def in_the_way(b: Box, to: Shift) -> bool:
        """Does something still stand in the place it would have slid to, no further from the point than this part?"""
        for i in range(-abs(b[0] - itself[0]) // w, abs(b[0] - itself[0]) // w + 1):
            there = itself[0] + i * w + to[0], itself[1] + to[1], itself[2] + i * w + to[0], itself[3] + to[1]
            if there[0] < reach[0] or there[1] < reach[1] or there[2] > reach[2] or there[3] > reach[3] or foreign is not None and foreign(there):
                continue
            if _strength(old.lines(there)) >= PLAIN and _strength(new.lines(there)) >= PLAIN and pair.closely(there, (0, 0)) <= SAME and pair.only_one(there):
                return True
        return False

    for b, stands in stays.items():
        if n == MOST or here and b[1] != itself[1]:
            break
        if foreign is not None and foreign(b):
            continue
        stands = stands or _ink_left(old.lines(b), new.lines(b)) <= THERE
        if stands and lost and b[1] == itself[1]:
            aside.append(b)
        if stands and (votes or lost or here) or not pair.only_one(b):  # a border, a button every row has: that says nothing
            continue
        if stands:
            here = True
            continue
        n += 1
        to = pair.gone_to(b)
        if here:
            if to is not None and written and like_it(to) and not pair.exchanged(b, to):
                return LOST
        elif busy is not None and busy(b) and (to is None or not like_it(to)):  # a list that never stands still changes too, but goes on in one piece
            continue
        elif to is None:
            lost = True
        elif b[1] == itself[1] and pair.exchanged(b, to):
            traded = traded or to
        elif b[1] == itself[1] and in_the_way(b, to):
            doubt = True
        elif any(max(abs(to[0] - v[0]), abs(to[1] - v[1])) <= NEAR for v in votes):
            votes, sure = [to], True
            break
        else:
            votes.append(to)
            sure = b[1] == itself[1]  # above or below, one part alone can be the end of the list, which moves without its rows
    if here:
        return None
    if not votes and traded is not None:  # two rows that have changed places: nothing in this one stands
        if any(map(pair.only_one, aside)):
            return None
        votes, sure = [traded], True
    if sure and len(votes) == 1:
        if like_it(votes[0]) or _strength(mine) < PLAIN:
            return votes[0]
    return LOST if (lost or votes or doubt) and written and pair.has_twin(itself) else None
