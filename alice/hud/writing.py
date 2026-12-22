"""Words that appear the way they are written: from the first letter to the last, instead of all at once.

What ALICE writes on the screen (a note, the label at a mark, Guide's sentence, the words beside her pointer) has its final
size and place from the first frame on; only its letters come one after the other. Each one fades in with her colour in it
and takes the text's own as the next ones follow. The hand is always far ahead of the eye: a word takes a third of a second,
the longest note `LONGEST`, and words that come in pieces are caught up with at once.

`Hand` knows how far a text is written, `Page` holds its pictures and makes the one for now. Neither opens a window.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Sequence

from PIL import Image

LIFT, GO_ON = 0.3, 0.15  # s: the least a new text takes, and one that only grew
SPEED = 160.0  # letters a second on top of that; read_seconds counts 22 for the eye
LONGEST = 1.2  # s, however long the text is
EDGE = 20.0  # px at k=1: the letters fade in over this width
WARM = 52.0  # px at k=1: and have her colour in them for this one
AFTER = 9  # letters the hand goes on behind the last one, so that this one is finished too


class Hand:
    """How much of a text is written. `write` as often as you like: only what changed is written."""

    def __init__(self) -> None:
        self.text: str | None = None
        self._from, self._to, self._at, self._takes = 0.0, 0.0, 0.0, 0.0

    def write(self, text: str, now: float, again: bool = False, still: bool = False) -> None:
        """`again`: from the first letter, also where it begins like the one before. `still`: all of it is there at once."""
        if self.text == text and not again:
            return
        old, self.text = self.text or "", text
        same = 0 if again else next((i for i, (a, b) in enumerate(zip(old, text)) if a != b), min(len(old), len(text)))
        self._from, self._at = min(self.letters(now), float(same)), now
        self._to = float(len(text) + AFTER)
        self._takes = 0.0 if still or not text else min(LONGEST, (GO_ON if same else LIFT) + (len(text) - self._from) / SPEED)

    def letters(self, now: float) -> float:
        """The hand is at this letter; behind the last one when it is done."""
        if self._takes <= 0 or now >= self._at + self._takes:
            return self._to
        return self._from + (self._to - self._from) * max(0.0, now - self._at) / self._takes

    def busy(self, now: float) -> bool:
        return self._takes > 0 and now < self._at + self._takes


@dataclass(frozen=True)
class Row:
    """One line of a page: its band of the picture, where it begins, and how far from there each letter ends."""

    top: int
    bottom: int
    x: float
    stops: tuple[float, ...]  # len(line) + 1 of them, the first is 0

    def reach(self, letters: float, on: float) -> float:
        """Where the hand is after this many letters of the line; behind its end it goes on by `on` px a letter."""
        n = len(self.stops) - 1
        if letters >= n:
            return self.x + self.stops[-1] + (letters - n) * on
        i = int(letters)
        return self.x + self.stops[i] + (self.stops[i + 1] - self.stops[i]) * (letters - i)


@lru_cache(maxsize=256)
def stops(line: str, f: Any, tracking: float, before: float = 0.0) -> tuple[float, ...]:
    """Where each letter of a line ends, as style.text sets it. `before`: px a list's dot or box takes in front."""
    head = (0.0,) if not before else (0.0, before)
    return (*head, *(before + max(0.0, f.getlength(line[:i]) + tracking * f.size * (i - 1)) for i in range(1, len(line) + 1)))


def rows(lines: Sequence[tuple[float, float, tuple[float, ...]]], height: int) -> tuple[Row, ...]:
    """(middle, x, stops) of each line -> rows that share the whole height between them, so no pixel is left out."""
    out = []
    for i, (y, x, at) in enumerate(lines):
        top = 0 if i == 0 else round((lines[i - 1][0] + y) / 2)
        bottom = height if i == len(lines) - 1 else round((y + lines[i + 1][0]) / 2)
        out.append(Row(top, bottom, x, at))
    return tuple(out)


@lru_cache(maxsize=8)
def _ramp(w: int) -> Image.Image:
    """A strip one pixel high that falls from 255 to 0, softly at both ends."""
    out = Image.new("L", (w, 1))
    out.putdata([round(255 * (0.5 + 0.5 * math.cos(math.pi * (i + 0.5) / w))) for i in range(w)])
    return out


@dataclass(frozen=True)
class Page:
    """A text's pictures, all of one size: without its letters, with them, and with them in her colour."""

    bare: Image.Image
    full: Image.Image
    warm: Image.Image
    rows: tuple[Row, ...]
    k: float = 1.0

    def at(self, letters: float) -> Image.Image:
        """The page with this many letters written. Only the lines the hand is at are worked out anew."""
        out, w = self.bare.copy(), self.bare.width
        edge, warm = max(2, round(EDGE * self.k)), max(4, round(WARM * self.k))
        for row in self.rows:
            if letters <= 0:
                break
            x, box = round(row.reach(letters, 1.1 * warm / AFTER)), (0, row.top, w, row.bottom)
            line = self.full.crop(box)
            if x - warm < row.x + row.stops[-1]:
                size = (w, row.bottom - row.top)
                there = Image.new("L", (w, 1), 0)  # written: up to the hand, and softly there
                there.paste(255, (0, 0, max(0, x - edge), 1))
                there.paste(_ramp(edge), (x - edge, 0))
                fresh = Image.new("L", (w, 1), 255)  # her colour: at the hand, less and less behind it
                fresh.paste(0, (0, 0, max(0, x - warm), 1))
                fresh.paste(_ramp(warm).transpose(Image.Transpose.FLIP_LEFT_RIGHT), (x - warm, 0))
                line = Image.composite(self.warm.crop(box), line, fresh.resize(size))
                line = Image.composite(line, self.bare.crop(box), there.resize(size))
            out.paste(line, box)
            letters -= len(row.stops)  # and the space to the next line
        return out
