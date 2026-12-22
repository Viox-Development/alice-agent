"""Letters for a pen: the middle line of each stroke of a font, as somebody would write it.

A model that writes "Merhaba" as points gets letters nobody can read, and the outline of a font is a hollow letter. So the
words are set in a font of this computer (a handwriting one when the drawing asks for it) and thinned until one line is left
in the middle of each stroke. It works for every script the font has.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from alice.tools.svg import Point, Shape

HIGH = 56  # px the words are thinned at; the lines are made larger or smaller afterwards
SPUR = 7  # px: a side branch shorter than this comes from the thinning, not from the letter
HAND = ("Inkfree.ttf", "segoepr.ttf", "segoesc.ttf", "Bradley Hand Bold.ttf", "Noteworthy.ttc", "Chalkboard.ttc", "comic.ttf")
PLAIN = ("segoeui.ttf", "arial.ttf", "Helvetica.ttc", "Arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "NotoSans-Regular.ttf")


@lru_cache(maxsize=4)
def _font(hand: bool) -> Any:
    from PIL import ImageFont

    for name in (*(HAND if hand else ()), *PLAIN):
        try:
            return ImageFont.truetype(name, HIGH)
        except OSError:
            continue
    return ImageFont.load_default(HIGH)


def _thin(dots: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """One pixel in the middle of every stroke (Zhang and Suen)."""
    round_ = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
    while True:
        before = len(dots)
        for turn in (0, 1):
            gone = []
            for x, y in dots:
                n = [(x + dx, y + dy) in dots for dx, dy in round_]
                if not 2 <= sum(n) <= 6 or sum(not a and b for a, b in zip(n, n[1:] + n[:1])) != 1:
                    continue
                up, right, down, left = n[0], n[2], n[4], n[6]
                if turn == 0 and not (up and right and down) and not (right and down and left) or \
                        turn and not (up and right and left) and not (up and down and left):
                    gone.append((x, y))
            dots.difference_update(gone)
        if len(dots) == before:
            return dots


def _traced(dots: set[tuple[int, int]]) -> list[list[Point]]:
    """The thin pixels as lines: from each end and each crossing to the next."""
    def near(p: tuple[int, int]) -> list[tuple[int, int]]:
        x, y = p
        straight = [q for q in ((x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y)) if q in dots]
        # Round a corner only where there is no way along its sides
        return straight + [(x + dx, y + dy) for dx in (-1, 1) for dy in (-1, 1)
                           if (x + dx, y + dy) in dots and (x + dx, y) not in dots and (x, y + dy) not in dots]

    knots = {p for p in dots if len(near(p)) != 2}
    done: set[frozenset[tuple[int, int]]] = set()
    lines: list[list[tuple[int, int]]] = []

    def follow(a: tuple[int, int], b: tuple[int, int]) -> None:
        row = [a, b]
        done.add(frozenset((a, b)))
        while row[-1] not in knots and row[-1] != row[0]:
            step = next((q for q in near(row[-1]) if frozenset((row[-1], q)) not in done), None)
            if step is None:
                break
            done.add(frozenset((row[-1], step)))
            row.append(step)
        lines.append(row)

    for p in sorted(knots):
        ways = near(p)
        if not ways:
            lines.append([p, p])  # the dot of an i
        for q in ways:
            if frozenset((p, q)) not in done:
                follow(p, q)
    on = {p for row in lines for p in row}
    for p in sorted(dots - on):  # rings: an o has neither end nor crossing
        if p not in on:
            follow(p, near(p)[0])
            on.update(lines[-1])
    ends = {p for p in knots if len(near(p)) == 1}
    kept = [row for row in lines if not (len(row) < SPUR and (row[0] in ends) != (row[-1] in ends))]
    return _joined([[(float(x), float(y)) for x, y in row] for row in kept])


def _joined(lines: list[list[Point]]) -> list[list[Point]]:
    """Lines that go straight on across a crossing are one stroke of the pen."""
    def way(row: list[Point]) -> tuple[float, float]:  # the direction in which it leaves its first point
        far = row[min(5, len(row) - 1)]
        d = math.dist(row[0], far) or 1.0
        return (far[0] - row[0][0]) / d, (far[1] - row[0][1]) / d

    lines = [row for row in lines if row]
    while True:
        best = None
        for i, a in enumerate(lines):
            for j in range(i + 1, len(lines)):
                b = lines[j]
                for ta in (a, a[::-1]):
                    for tb in (b, b[::-1]):
                        if len(a) > 2 and len(b) > 2 and math.dist(ta[0], tb[0]) <= 1.5:
                            (ux, uy), (vx, vy) = way(ta), way(tb)
                            turn = ux * vx + uy * vy
                            if turn < -0.6 and (best is None or turn < best[0]):
                                best = (turn, i, j, ta[::-1] + tb)
        if best is None:
            return lines
        _turn, i, j, row = best
        lines = [r for n, r in enumerate(lines) if n not in (i, j)] + [row]


@lru_cache(maxsize=64)
def _written(text: str, hand: bool) -> tuple[tuple[tuple[Point, ...], ...], float]:
    """The lines of a text HIGH px high, from the left end of the line it stands on, and how long it is."""
    from PIL import Image, ImageDraw

    from alice.tools.penplan import neat

    font = _font(hand)
    long = float(font.getlength(text))
    img = Image.new("L", (round(long) + 2 * HIGH, 3 * HIGH), 0)
    ImageDraw.Draw(img).text((HIGH, 2 * HIGH), text, font=font, fill=255, anchor="ls")
    raw, w = img.tobytes(), img.width
    dots = {(i % w, i // w) for i, v in enumerate(raw) if v > 110}
    lines = [neat(row, 0.9) for row in _traced(_thin(dots))]
    return tuple(tuple((x - HIGH, y - 2 * HIGH) for x, y in row) for row in lines), long


def write(shape: Shape, scale: float) -> list[list[Point]]:
    """The strokes of a text; `shape.lines` holds the pixel where it stands, `scale` is px for one unit of the drawing."""
    lines, long = _written(shape.text[:200], shape.hand)
    k = shape.size * scale / HIGH
    x0, y0 = shape.lines[0][0]
    c, s = math.cos(math.radians(shape.turn)), math.sin(math.radians(shape.turn))
    before = shape.width * long  # centred, or up to the point
    return [[(x0 + ((x - before) * c - y * s) * k, y0 + ((x - before) * s + y * c) * k) for x, y in row] for row in lines]
