"""Where is the thing called so, at this moment?

A step of `hands` can name its target instead of pointing at it. What a menu, a form or the next page will look like isn't known when
the steps are written, so with points alone each of them needs a new picture and another answer of the model. A name is looked for right
before its step: among the things Windows knows of in the window she works in and what has opened over it, and where that is empty (a
game, a canvas) in the words of the picture. It waits for the thing to come, takes it only when there is one, and says so otherwise.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

from alice.reflex.close_up import Region

LIMIT = 6.0  # s for it to come
EVERY = 0.08
READS = 0.9  # s between two readings of the picture
RESTS = 4  # px: two looks in which it is at the same place
# UI Automation's numbers of what can be pressed or written in. A text or a picture with the same name is what stands beside it or in it
PRESSED = {50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50024, 50029, 50031}
FIELDS = {50003, 50004, 50030, 50016}  # combo box, edit, document, spinner


@dataclass
class Spot:
    name: str
    x: int
    y: int
    kind: int = 0


class NotThere(Exception):
    pass


def windows(hand: Any = None) -> list[int]:
    """Windows: the one she works in, and what lies before it and belongs to the same program (a menu, a list, a question)."""
    from alice.modes import drive

    front = drive._window_at(None)
    first = hand.keyboard_window() if hand is not None else 0
    out = [h for h in (first, front[0] if front else 0) if h]
    try:
        import ctypes
        from ctypes import wintypes

        u, pids = ctypes.windll.user32, set()  # type: ignore[attr-defined]
        pid = wintypes.DWORD()
        for h in out[:1]:
            u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
            pids.add(pid.value)
        over: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
        def each(h: Any, _l: Any) -> bool:
            if u.IsWindowVisible(h) and int(h) not in out:
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value in pids:
                    over.append(int(h))
            return int(h) != (out[0] if out else 0) and len(over) < 6  # from the front to the back: hers ends it

        u.EnumWindows(each, 0)
        out = [*over, *out]
    except Exception:  # noqa: BLE001 - the window itself is there
        pass
    return list(dict.fromkeys(out))


def named(want: str, screen: Region, hand: Any = None, field: bool = False) -> list[Spot] | None:
    """The things with this name there are now, the best first. None: Windows can't be asked."""
    if sys.platform != "win32":
        return None
    try:
        from alice.tools import named as n

        ask, edges = n._asks(), (screen.left, screen.top, screen.left + screen.width, screen.top + screen.height)
        things = [t for h in windows(hand) for t in ask._in(h, want, edges) if n.called(want, t.name) == 1 and t.kind not in n._HOLDERS - {50030}]
    except Exception:  # noqa: BLE001 - no UI Automation here
        return None
    return best(want, things, field)


def best(want: str, things: list[Any], field: bool = False) -> list[Spot]:
    from alice.reflex.target import tokens
    from alice.tools.named import _area, _shared

    words = len(tokens(want))
    kinds = FIELDS if field else PRESSED

    def rank(t: Any) -> tuple[int, int, float]:
        return (0 if len(tokens(t.name)) == words else 1, 0 if t.kind in kinds else 1, _area(t.rect))

    rows: list[Any] = []
    for t in sorted(things, key=rank):
        if not any(min(_area(t.rect), _area(o.rect)) * 0.5 < _shared(t.rect, o.rect) for o in rows):  # a button and the text in it are one
            rows.append(t)
    if not rows:
        return []
    top = rank(rows[0])[:2]
    return [Spot(t.name, round((t.rect[0] + t.rect[2]) / 2), round((t.rect[1] + t.rect[3]) / 2), t.kind) for t in rows if rank(t)[:2] == top]


def written(want: str, screen: Region) -> list[Spot]:
    """The same from the words in the picture of the window in front."""
    from alice.reflex.close_up import capture
    from alice.reflex.perceive import ocr_available, ocr_image
    from alice.reflex.target import tokens
    from alice.tools.named import called
    from alice.tools.until import front_part

    if not ocr_available()[0]:
        return []
    part, out, words = front_part(screen), [], len(tokens(want))
    try:
        for line, (x0, y0, x1, y1) in ocr_image(capture(part)):
            if called(want, line) == 1 and len(tokens(line)) <= words + 2:
                out.append(Spot(line, part.left + round((x0 + x1) / 2 * part.width), part.top + round((y0 + y1) / 2 * part.height)))
    except Exception:  # noqa: BLE001 - one bad reading: the next one may work
        return []
    return out


def find(want: str, screen: Region, pause: Callable[[float], None], hand: Any = None, near: tuple[int, int] | None = None, field: bool = False,
         limit: float = LIMIT, look: Callable[[], list[Spot] | None] | None = None, read: Callable[[], list[Spot]] | None = None) -> Spot:
    """The one thing with this name, once it is there and rests. NotThere says why there is none to take."""
    look = look or (lambda: named(want, screen, hand, field))
    read = read or (lambda: written(want, screen))
    end, read_at, last = time.monotonic() + limit, time.monotonic() - READS / 2, None
    found: list[Spot] = []
    while True:
        got = look()
        if not got and time.monotonic() - read_at >= READS:
            got, read_at = read(), time.monotonic()
        found = got or []
        if near is not None and found:
            found = [min(found, key=lambda s: (s.x - near[0]) ** 2 + (s.y - near[1]) ** 2)]
        if len(found) == 1:
            if last is not None and abs(found[0].x - last.x) <= RESTS and abs(found[0].y - last.y) <= RESTS:
                return found[0]
            last = found[0]
        else:
            last = None
        if time.monotonic() >= end:
            break
        pause(EVERY)
    if len(found) > 1:
        def at(s: Spot) -> str:
            return f"[{(s.y - screen.top) / screen.height * 1000:.0f}, {(s.x - screen.left) / screen.width * 1000:.0f}]"

        raise NotThere(f'{len(found)} things are called "{want[:60]}", at {", ".join(at(s) for s in found[:4])}. Give the point of the one you mean as well')
    raise NotThere(f'nothing called "{want[:60]}" came in {limit:.0f} s')
