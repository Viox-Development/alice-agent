"""How to draw a picture with one pen and one paint bucket: from shapes that lie on each other to lines and fills.

A picture as a model writes it (alice/tools/svg.py) is painted from the back to the front, each shape over the ones
before it. A pen can't cover anything, and a bucket fills up to the next line. So this works out what an artist would:
which part of each outline can be seen, which areas the outlines leave and what colour each of them gets, and what is so
small that the pen fills it better. It knows nothing of the subject, of the app or of the mouse; alice/tools/sketch.py
sends what comes out of it.

Everything here is in pixels of the drawing's own rectangle. Only Pillow is needed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from alice.tools.svg import Colour, Drawing, Point, Shape

NEAT = 0.7  # px a line may be off so that it needs fewer points
SMALL = 5  # times the pen's width: what is narrower is filled with the pen, a click there would miss
DEEP = 12  # px from every line: further inside no place is better for a click
COVER = 0.85  # of the pen's width from one line of a filled area to the next
SHADE = 36_000  # px of lines at most for filling with the pen; more than that becomes hatching
OVER = 2  # px a line goes on under what covers it, so that no gap is left for the bucket
LEFT_OUT = 255  # in `wanted`: an area whose colour is not to be had


@dataclass
class Line:
    points: list[Point]
    colour: Colour
    closed: bool = False

    def length(self) -> float:
        return sum(math.dist(a, b) for a, b in zip(self.points, self.points[1:]))


@dataclass
class Area:
    at: tuple[int, int]
    size: int  # px
    colour: Colour
    deep: int  # px to the nearest line


@dataclass
class Plan:
    first: list[Line] = field(default_factory=list)  # outlines the bucket stops at
    areas: list[Area] = field(default_factory=list)
    shades: list[Line] = field(default_factory=list)  # what the pen fills
    last: list[Line] = field(default_factory=list)  # what goes on top of all that is filled
    missing: list[tuple[Colour, tuple[int, int]]] = field(default_factory=list)  # fills without a colour to do them in
    wanted: Any = None  # "L": for each pixel the number of its fill, 0 = none
    colours: list[Colour] = field(default_factory=list)  # number n of `wanted` is colours[n - 1]


# ------------------------------------------------------------------ lines
def neat(points: list[Point], off: float = NEAT) -> list[Point]:
    """The same line with the fewest points (Douglas-Peucker)."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    todo = [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        long = math.hypot(dx, dy)
        worst, at = off, 0
        for i in range(a + 1, b):
            x, y = points[i]
            d = abs(dx * (y - ay) - dy * (x - ax)) / long if long > 1e-9 else math.hypot(x - ax, y - ay)
            if d > worst:
                worst, at = d, i
        if at:
            keep[at] = True
            todo += [(a, at), (at, b)]
    return [p for p, k in zip(points, keep) if k]


def walk(points: list[Point]) -> list[Point]:
    """The line pixel by pixel."""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(math.dist(a, b)))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(1, n + 1)]
    return out


def seen(points: list[Point], shows: Callable[[int, int], bool]) -> list[list[Point]]:
    """The parts of a line that can be seen."""
    way = walk(points)
    runs: list[list[int]] = []
    for i, (x, y) in enumerate(way):
        if shows(round(x), round(y)):
            if runs and runs[-1][1] == i - 1:
                runs[-1][1] = i
            else:
                runs.append([i, i])
    if not runs:
        return []
    ring = math.dist(way[0], way[-1]) < 1.5
    if ring and len(runs) > 1 and runs[0][0] == 0 and runs[-1][1] == len(way) - 1:
        a, _end = runs.pop()
        head = runs.pop(0)
        runs.append([a, len(way) + head[1]])
        way = way + way
    whole = len(runs) == 1 and runs[0] == [0, len(way) - 1]
    out = []
    for a, b in runs:
        if not whole:
            if b - a < 2:
                continue
            a, b = max(0, a - OVER), min(len(way) - 1, b + OVER)
        out.append(neat(way[a:b + 1]))
    return out


def broad(points: list[Point], width: float, pen: float) -> list[Point]:
    """A line broader than the pen: back and forth beside itself until it is as broad as it should be."""
    n = min(14, math.ceil((width - pen) / (COVER * pen)) + 1)
    if n < 2:
        return points
    way = walk(points)
    way = [*way[::max(1, round(pen))], way[-1]]
    ring = len(way) > 3 and math.dist(way[0], way[-1]) < 1.5
    normals = []
    for i in range(len(way)):
        a, b = way[i - 1 if i or not ring else -2], way[i + 1] if i + 1 < len(way) else way[1] if ring else way[i]
        if i == 0 and not ring:
            a = way[0]
        d = math.dist(a, b) or 1.0
        normals.append((-(b[1] - a[1]) / d, (b[0] - a[0]) / d))
    out: list[Point] = []
    for k in range(n):
        off = (k / (n - 1) - 0.5) * (width - pen)
        row = neat([(x + nx * off, y + ny * off) for (x, y), (nx, ny) in zip(way, normals)])
        out += row[::-1] if k % 2 else row
    return out


# ------------------------------------------------------------------ areas
def covers(rows: list[list[Point]], size: tuple[int, int], even_odd: bool) -> Any:
    """The inside of a shape, 255 where it is."""
    from PIL import Image, ImageChops, ImageDraw

    def turn(row: list[Point]) -> float:
        return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(row, row[1:] + row[:1]))

    rows = [r for r in rows if len(r) > 2]
    out = Image.new("L", size, 0)
    if not rows:
        return out
    way = turn(max(rows, key=lambda r: abs(turn(r))))
    for row in sorted(rows, key=lambda r: -abs(turn(r))):
        one = Image.new("L", size, 0)
        ImageDraw.Draw(one).polygon([(round(x), round(y)) for x, y in row], fill=255, outline=255)
        if even_odd:
            out = ImageChops.difference(out, one)
        elif turn(row) * way >= 0:
            out = ImageChops.lighter(out, one)
        else:
            out = ImageChops.subtract(out, one)
    return out


def _runs(row: bytes) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(rb"[^\0]+", row)]


def _parts(mask: Any) -> list[list[tuple[int, int, int]]]:
    """The connected parts of a mask, each as (y, from, to) runs."""
    w, h = mask.size
    raw = mask.tobytes()
    parent: list[int] = []
    rows: list[tuple[int, int, int]] = []

    def top(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    above: list[tuple[int, int, int]] = []
    for y in range(h):
        here = []
        j = 0
        for a, b in _runs(raw[y * w:(y + 1) * w]):
            n = len(parent)
            parent.append(n)
            rows.append((y, a, b))
            here.append((a, b, n))
            while j < len(above) and above[j][1] <= a:
                j += 1
            k = j
            while k < len(above) and above[k][0] < b:
                parent[top(above[k][2])] = top(n)
                k += 1
        above = here
    found: dict[int, list[tuple[int, int, int]]] = {}
    for i, row in enumerate(rows):
        found.setdefault(top(i), []).append(row)
    return list(found.values())


def _depth(mask: Any) -> tuple[bytes, int]:
    """For each second pixel of a mask, both ways, how far it is from the edge, up to DEEP; and how many there are in a row."""
    from PIL import ImageChops, ImageFilter, ImageOps

    # The picture's own edge is one too. A half-size pixel counts only when all four it stands for are inside
    small = ImageOps.expand(ImageOps.crop(mask, 1), 1, 0).reduce(2).point([0] * 255 + [255])
    deep = small.point([0] + [2] * 255)
    for _i in range(DEEP // 2 - 1):
        small = small.filter(ImageFilter.MinFilter(3))
        if small.getbbox() is None:
            break
        deep = ImageChops.add(deep, small.point([0] + [2] * 255))
    return deep.tobytes(), deep.width


def areas(mask: Any, colour: Colour) -> list[tuple[Area, list[tuple[int, int, int]]]]:
    """The connected parts of a mask with the best place for a click in each."""
    if mask.getbbox() is None:
        return []
    deep, w = _depth(mask)
    out = []
    for part in _parts(mask):
        best, at = 0, (part[0][1], part[0][0])
        long = 0
        for y, a, b in part:
            row = deep[y // 2 * w + a // 2:y // 2 * w + (b + 1) // 2]
            most = max(row, default=0)
            if most > best or most == best and most and b - a > long:
                best, long = most, b - a
                first, final = row.index(most), row.rindex(most)
                mid = (first + final) // 2
                at = min(b - 1, (a // 2 + (mid if row[mid] == most else first)) * 2 + 1), y
        out.append((Area(at, sum(b - a for _y, a, b in part), colour, best), part))
    return out


def painted(part: list[tuple[int, int, int]], size: tuple[int, int]) -> Any:
    """The mask of one part."""
    from PIL import Image, ImageDraw

    out = Image.new("L", size, 0)
    d = ImageDraw.Draw(out)
    for y, a, b in part:
        d.line([(a, y), (b - 1, y)], fill=255)
    return out


def shade(mask: Any, pen: float, step: float) -> list[list[Point]]:
    """The pen's way over an area, back and forth, never over its edge."""
    from PIL import ImageFilter

    around = mask.getbbox()
    if around is None:
        return []
    inner = mask.copy()
    part = mask.crop(around)
    for _i in range(max(0, round((pen - 1) / 2))):
        part = part.filter(ImageFilter.MinFilter(3))
    inner.paste(part, around)
    box = inner.getbbox()
    if box is None:  # narrower than the pen: one touch along it
        box = around
        x, y = (box[0] + box[2] - 1) / 2, (box[1] + box[3] - 1) / 2
        wide = box[2] - box[0] > box[3] - box[1]
        r = max(0.0, (max(box[2] - box[0], box[3] - box[1]) - pen) / 2)
        return [[(x - r, y), (x + r, y)] if wide else [(x, y - r), (x, y + r)]]
    raw, w = inner.tobytes(), inner.width
    ways: list[tuple[list[Point], int, int, int]] = []  # the way so far, its last run and its row
    n = max(1, round((box[3] - box[1] - 1) / step))
    for k in range(n + 1):
        y = min(box[3] - 1, round(box[1] + (box[3] - 1 - box[1]) * k / n))
        free = [i for i, way in enumerate(ways) if way[3] == k - 1]
        for a, b in _runs(raw[y * w:(y + 1) * w]):
            i = next((i for i in free if ways[i][1] < b and a < ways[i][2]), None)
            if i is None:
                ways.append(([(a, y), (b - 1, y)], a, b, k))
                continue
            free.remove(i)
            way = ways[i][0]
            near = abs(way[-1][0] - a) <= abs(way[-1][0] - (b - 1))
            row: list[Point] = [(a, y), (b - 1, y)] if near else [(b - 1, y), (a, y)]
            (x0, y0), x1 = way[-1], row[0][0]
            if step > 2 * pen and (abs(x1 - x0) > 1.5 * step or not all(
                    raw[round(y0 + (y - y0) * t) * w + round(x0 + (x1 - x0) * t)] for t in (0.25, 0.5, 0.75))):
                ways[i] = (way, a, b, -9)  # the way there would be seen
                ways.append((row, a, b, k))
                continue
            way += row
            ways[i] = (way, a, b, k)
    return [way for way, *_rest in ways]


# ------------------------------------------------------------------ the whole
def fitted(drawing: Drawing, width: int, height: int) -> Callable[[Point], Point]:
    """From the viewBox to pixels, the same scale both ways: a circle stays one on a screen that is three times as wide as high."""
    left, top, w, h = drawing.box
    k = min((width - 1) / w, (height - 1) / h)
    dx, dy = (width - 1 - w * k) / 2 - left * k, (height - 1 - h * k) / 2 - top * k
    return lambda p: (p[0] * k + dx, p[1] * k + dy)


def make(drawing: Drawing, width: int, height: int, pen: float, paper: Colour, bucket: bool,
         line_colour: Callable[[Colour], Colour], fill_colour: Callable[[Colour], Colour | None],
         letters: Callable[[Shape, float], list[list[Point]]] | None = None) -> Plan:
    """`line_colour` and `fill_colour` give the colour there is for one the drawing asks for; None: there is none like it."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    size = (width, height)
    place = fitted(drawing, width, height)
    k = math.dist(place((0, 0)), place((1, 0)))
    pen = max(1.0, pen)
    empty = Image.new("L", size, 0)
    plan = Plan(wanted=empty.copy())

    def number(colour: Colour | None) -> int:
        if colour is None:
            return LEFT_OUT
        if colour not in plan.colours:
            plan.colours.append(colour)
        return min(LEFT_OUT - 1, plan.colours.index(colour) + 1)

    rows: list[tuple[Shape, list[list[Point]], Any, Colour | None, bool, Any]] = []
    for s in drawing.shapes:
        if s.text:
            lines = letters(Shape(**{**vars(s), "lines": [[place(s.lines[0][0])]]}), k) if letters else []
            rows.append((s, lines, None, None, False, None))
            continue
        lines = [[place(p) for p in row] for row in s.lines]
        mask, colour, small, under = None, None, False, None
        if s.fill is not None:
            mask = covers(lines, size, s.even_odd)
            box = mask.getbbox()
            if box is None:
                mask = None
            else:
                colour = fill_colour(s.fill)
                xs, ys = zip(*(p for row in lines for p in row))
                small = not bucket or min(max(xs) - min(xs), max(ys) - min(ys)) < SMALL * pen
                under = plan.wanted if colour == paper else None
                if colour is None:
                    middle = areas(mask, (0, 0, 0))
                    plan.missing.append((s.fill, max(middle, key=lambda a: a[0].size)[0].at))
                if not small:
                    plan.wanted = plan.wanted.copy() if under is not None else plan.wanted
                    plan.wanted.paste(number(colour), mask=mask)
        rows.append((s, lines, mask, colour, small, under))

    final = plan.wanted.load()
    n_paper = number(paper)
    over_all, over_big = empty.copy(), empty.copy()  # what the shapes further in front cover
    first: list[list[Line]] = []
    last: list[list[Line]] = []
    fills: list[tuple[Any, Colour]] = []

    def inside(x: int, y: int) -> bool:
        return 0 <= x < width and 0 <= y < height

    for s, lines, mask, colour, small, under in reversed(rows):
        above = (over_big if mask is not None and not small else over_all).load()

        def open_(x: int, y: int, above: Any = above) -> bool:
            return inside(x, y) and not above[x, y]

        def on_fill(x: int, y: int, above: Any = above) -> bool:
            return inside(x, y) and not above[x, y] and final[x, y] not in (0, n_paper)

        stroke = line_colour(s.stroke) if s.stroke is not None else None
        here: list[Line] = []
        borders: list[Line] = []
        if stroke is not None:
            # White lines on white paper are drawn where they lie on something
            for row in lines:
                for part in seen(row, on_fill if stroke == paper else open_):
                    wide = s.width * k if not s.text else 0.0
                    here.append(Line(broad(part, wide, pen) if wide > 1.8 * pen else part, stroke))
        if mask is not None:
            bare = stroke is None or stroke == paper
            tint = colour if colour is not None else line_colour(s.fill or (0, 0, 0))
            for row in lines:
                ends = [row[-1], row[0]] if math.dist(row[0], row[-1]) > 1 else []
                for border in ([row + ends[1:]] if bare else [ends] if ends else []):
                    if colour == paper and small:
                        borders += [Line(p, paper) for p in seen(border, on_fill)]
                    elif colour == paper and under is not None:
                        # The border of something white on something blue is a blue one
                        below = under.load()
                        for n in range(1, len(plan.colours) + 1):
                            if n != n_paper:
                                borders += [Line(p, plan.colours[n - 1]) for p in seen(
                                    border, lambda x, y, n=n, below=below: open_(x, y) and below[x, y] == n)]
                    elif tint != paper:
                        borders += [Line(p, tint) for p in seen(border, open_)]
            if small and colour is not None:
                fills.append((ImageChops.subtract(mask, over_all), colour))
        if mask is not None and not small:
            white = [ln for ln in here if ln.colour == paper]
            first.append([*borders, *(ln for ln in here if ln.colour != paper)])
            last.append(white)
        else:
            last.append([*borders, *here])
        if mask is not None:
            box = mask.getbbox()
            edge = mask.crop(box).filter(ImageFilter.MinFilter(3))  # an outline that both shapes share is still seen
            over_all.paste(255, box, edge)
            if not small:
                over_big.paste(255, box, edge)

    plan.first = [ln for some in reversed(first) for ln in some]
    for along in ([(x, 0) for x in range(width)], [(x, height - 1) for x in range(width)],
                  [(0, y) for y in range(height)], [(width - 1, y) for y in range(height)]):
        # What goes on beyond the drawing ends at its edge, and the bucket has to stop there too
        for n, colour in enumerate(plan.colours, 1):
            if n != n_paper:
                at_edge = [final[p] == n for p in along]
                for m in re.finditer(rb"\x01{3,}", bytes(at_edge)):
                    plan.first.append(Line([along[m.start()], along[m.end() - 1]], colour))
    ink = empty.copy()
    d = ImageDraw.Draw(ink)
    for ln in plan.first:
        d.line([(round(x), round(y)) for x, y in ln.points], fill=255, width=max(1, round(pen + 1)))
    dry = ImageChops.invert(ink)
    for n, colour in enumerate(plan.colours, 1):
        if n == n_paper:
            continue
        mask = ImageChops.darker(plan.wanted.point([255 if i == n else 0 for i in range(256)]), dry)
        for area, part in areas(mask, colour):
            if area.deep >= 4 or area.deep == 2 and area.size > 12 * pen:
                plan.areas.append(area)
            elif area.size > 2 * pen * pen:
                fills.append((painted(part, size), colour))
    # Small things are filled well, and what is left of the time is shared by the large ones
    room, steps, sizes = float(SHADE), {}, {i: m.histogram()[255] for i, (m, _c) in enumerate(fills)}
    for n, i in enumerate(sorted(sizes, key=lambda i: sizes[i])):
        steps[i] = max(COVER * pen, 1.0, sizes[i] * (len(sizes) - n) / max(room, 1.0))
        room -= sizes[i] / steps[i]
    for i, (mask, colour) in reversed(list(enumerate(fills))):
        step = steps[i]
        if colour != paper:
            plan.shades += [Line(neat(way), colour) for way in shade(mask, pen, step)]
        else:  # only where there is something to cover
            shows = ImageChops.darker(mask, plan.wanted.point([0 if i in (0, n_paper) else 255 for i in range(256)]))
            plan.shades += [Line(neat(way), colour) for way in shade(shows, pen, step)]
    plan.last = [ln for some in reversed(last) for ln in some]
    for ln in plan.last:  # each point costs time, and nobody sees a third of the pen's width; the bucket would, at a border
        ln.points = neat(ln.points, min(1.5, max(NEAT, 0.3 * pen)))
    return plan


def by_colour(lines: list[Line]) -> Iterator[tuple[Colour, list[Line]]]:
    """All lines of a colour together, so that it is chosen once; within it each next to the one before."""
    order: list[Colour] = []
    for ln in lines:
        if ln.colour not in order:
            order.append(ln.colour)
    for colour in order:
        yield colour, [ln for ln in lines if ln.colour == colour]
