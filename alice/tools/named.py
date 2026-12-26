"""The thing with a name, near the place a live model gave.

A live model gets the screen as a picture made smaller. On a 3440 px wide screen a browser tab is 10 px high in it and its
title can't be read, and a place given in thousandths is easily two or three hundredths off: 34 px for each hundredth, so
the next tab. Taking "the control that lies there" then makes a wrong place look certain.

What the model does know is what the thing is called. `Search` asks Windows (UI Automation) for the things with that name in
the windows round that place, and `pick` takes the one that is meant: the nearest, unless none is near. It only reads.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from alice.reflex.target import same_word, tokens

Rect = tuple[float, float, float, float]  # left, top, right, bottom in pixels of the desktop

REACH = 80.0  # thousandths of the screen, each way: how far from the given place a thing still counts as "there"
MOST_FAR = 4  # this many places are told to the model when the name is somewhere else, more than once
BUDGET = 1.0  # s for all windows together
_WORDS = re.compile(r"[^\W_]+", re.U)
# UI Automation's numbers: what holds other things, and has their name only because the page or the window has it
_HOLDERS = {50032, 50030, 50033, 50018, 50037}  # window, document, pane, the strip of tabs, title bar
_NAME, _RECT, _KIND, _OFFSCREEN = 30005, 30001, 30003, 30022
_DESCENDANTS, _LOOSE = 4, 3  # without case, as a part of the name


@dataclass
class Thing:
    name: str
    rect: Rect
    el: Any = None
    kind: int = 0


@dataclass
class Found:
    near: Thing | None = None
    alone: bool = True  # no other thing has all of the name
    far: list[Thing] = field(default_factory=list)  # nearest first, only when nothing is near


def called(want: str, name: str) -> float:
    """How much of `want` is in this name: 0 = it is another thing. A long title may be cut off or misread in places, one or
    two words may not."""
    words, have = tokens(want), tokens(name)
    if not words or not have:
        return 0.0
    hit = sum(any(same_word(w, h) or (w is words[-1] and len(w) >= 3 and h.startswith(w)) for h in have) for w in words)
    got = hit / len(words)
    return got if got == 1 or (len(words) > 2 and got >= 0.7) else 0.0


def _off(box: Rect, r: Rect) -> tuple[float, float]:
    """How far the middle of the given box is outside of a thing, across and down."""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return max(r[0] - x, 0.0, x - r[2]), max(r[1] - y, 0.0, y - r[3])


def _area(r: Rect) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def pick(things: Iterable[Thing], want: str, box: Rect, screen: tuple[float, float], reach: float = REACH) -> Found:
    """The one that is meant. `screen`: its width and height in pixels."""
    from alice.hud.follow import overlap

    rows = []
    most = max(12 * _area(box), 0.03 * screen[0] * screen[1])
    for t in things:
        fit = called(want, t.name)
        if not fit or t.kind in _HOLDERS or _area(t.rect) > most:
            continue
        dx, dy = _off(box, t.rect)
        dx, dy = 1000 * dx / screen[0], 1000 * dy / screen[1]
        rows.append(((-fit, round((dx * dx + dy * dy) ** 0.5 / 4), -overlap(box, t.rect)), dx <= reach and dy <= reach, t))
    rows.sort(key=lambda r: r[0])
    near = next((t for _key, there, t in rows if there), None)
    far: list[Thing] = []
    for (fit_, *_rest), _there, t in rows:  # a link and the text in it are one thing
        if fit_ == -1 and not any(min(_area(t.rect), _area(o.rect)) * 0.5 < _shared(t.rect, o.rect) for o in far):
            far.append(t)
    if near is not None:
        return Found(near, not any(t is not near and min(_area(t.rect), _area(near.rect)) * 0.5 >= _shared(t.rect, near.rect) for t in far))
    return Found(None, far=far)


def _shared(a: Rect, b: Rect) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


class Search:
    """Asks UI Automation. To be used on the thread `uia` was made on."""

    def __init__(self, uia: Any, window: Callable[[float, float], int]):
        self.uia, self.window = uia, window  # window(x, y): the top window seen there

    def __call__(self, box: Rect, want: str, screen: Rect, reach: float = REACH) -> Found:
        """`screen`: the monitor the model was shown."""
        w, h = screen[2] - screen[0], screen[3] - screen[1]
        end, things = time.monotonic() + BUDGET, []
        for hwnd in self._windows(box, screen, reach):
            things += self._in(hwnd, want, screen)
            if time.monotonic() > end:
                break
        return pick(things, want, box, (w, h), reach)

    def _windows(self, box: Rect, screen: Rect, reach: float) -> list[int]:
        """The window at the place first, then those round it: a taskbar is narrower than a model's mistake."""
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        dx, dy = reach / 1000 * (screen[2] - screen[0]), reach / 1000 * (screen[3] - screen[1])
        out: list[int] = []
        for sx, sy in ((0, 0), (0, 1), (0, -1), (-1, 0), (1, 0)):
            px = min(max(x + sx * dx, screen[0]), screen[2] - 1)
            py = min(max(y + sy * dy, screen[1]), screen[3] - 1)
            hwnd = self.window(px, py)
            if hwnd and hwnd not in out:
                out.append(hwnd)
        return out[:3]

    def _in(self, hwnd: int, want: str | list[str], screen: Rect) -> list[Thing]:
        """What in this window has the longest word of the name in its own (a list: one of these words). The search runs in the program itself, so a page
        with thousands of things takes some hundredths of a second and not a call for each."""
        if isinstance(want, str):
            words = _WORDS.findall(want)
            if len(words) > 2:
                words = words[:-1]  # the last one of a title may be cut off
            words = [max(words, key=len)] if words else []
        else:
            words = want[:6]
        if not words:
            return []
        out: list[Thing] = []
        try:
            u = self.uia
            ask = u.CreateCacheRequest()
            for p in (_NAME, _RECT, _KIND):
                ask.AddProperty(p)
            has = u.CreatePropertyConditionEx(_NAME, words[0], _LOOSE)
            for word in words[1:]:
                has = u.CreateOrCondition(has, u.CreatePropertyConditionEx(_NAME, word, _LOOSE))
            cond = u.CreateAndCondition(has, u.CreatePropertyCondition(_OFFSCREEN, False))
            got = u.ElementFromHandle(hwnd).FindAllBuildCache(_DESCENDANTS, cond, ask)
            for i in range(min(got.Length, 400)):
                el = got.GetElement(i)
                r = el.CachedBoundingRectangle
                box = (float(r.left), float(r.top), float(r.right), float(r.bottom))
                x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                if box[2] - box[0] >= 2 and box[3] - box[1] >= 2 and screen[0] <= x < screen[2] and screen[1] <= y < screen[3]:
                    out.append(Thing(str(el.CachedName or "")[:200], box, el, int(el.CachedControlType)))
        except Exception:  # noqa: BLE001 - an older Windows, or a window that went away: found so far is what there is
            pass
        return out


def _asks() -> Search:
    from alice import uia

    uia.ready()
    from pywinauto.uia_defines import IUIA

    from alice.hud.follow import _Windows

    return Search(IUIA().iuia, _Windows().window)


def having(words: list[str], x: int, y: int, screen: Rect, reach: float) -> list[Thing]:
    """The things round a point that have one of these words in their name, without what only holds others."""
    import sys

    if sys.platform != "win32" or not words:
        return []
    try:
        box = (x - 8.0, y - 8.0, x + 8.0, y + 8.0)
        search = _asks()
        hwnd = search.window(x, y)
        w, h = screen[2] - screen[0], screen[3] - screen[1]
        out = []
        for t in search._in(hwnd, words, screen) if hwnd else []:
            dx, dy = _off(box, t.rect)
            if t.kind not in _HOLDERS and 1000 * dx / w <= reach and 1000 * dy / h <= reach and _area(t.rect) <= 0.03 * w * h:
                out.append(t)
        return out
    except Exception:  # noqa: BLE001 - no UI Automation here
        return []


def beside(want: str, x: int, y: int, screen: Rect, reach: float, only: bool = False, alone: bool = False) -> Thing | None:
    """For a click: the thing with this name at the point or right beside it. `only`: also further away, when nothing else has
    the name. `alone`: nothing at all when several have it. None where it can't be asked."""
    import sys

    if sys.platform != "win32":
        return None
    try:
        box = (x - 8.0, y - 8.0, x + 8.0, y + 8.0)
        found = _asks()(box, want, screen, reach)
        if alone and not found.alone:
            return None
        return found.near or (found.far[0] if only and len(found.far) == 1 else None)
    except Exception:  # noqa: BLE001 - no UI Automation here: the point is all there is
        return None
