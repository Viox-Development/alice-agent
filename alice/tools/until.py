"""Wait for something on the screen instead of for a number of seconds.

"Wait 3 seconds" is too long when the page is there after one and too short when it takes five. A `wait` step of `hands` can
name what it waits for: a window or a thing by its name, the end of one, any change, or the screen at rest. It goes on the
moment that is so, and gives up at its limit; the steps after it were chosen for a screen that did not come, so they are not
sent then.

A name is looked for in the window in front: its title, then its things (UI Automation), then, as a game or a canvas tells
nothing of what is drawn in it, the words in its picture. It only reads.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Callable

from alice.reflex.close_up import Region

THERE, GONE, CHANGE, STILL = "there", "gone", "change", "still"
KINDS = (THERE, GONE, CHANGE, STILL)
LIMIT, MOST = 10.0, 20.0  # s without and with `seconds`: a live model's tool call has 25
EVERY = 0.1  # s between two looks
READS = 0.8  # s between two readings of the words in a picture
QUIET = 0.45  # s without anything new for "still"
STARTS = 1.2  # s for the first sign that the last step did something: until then the screen is at rest because nothing began
AT_REST = 0.6  # s for a thing that has just come to be drawn completely
MOVES = 3  # times a place has changed lately: it does so by itself


def titled(want: str, title: str) -> bool:
    from alice.tools.named import called

    return bool(title) and called(want, title) > 0


def in_window(want: str, screen: Region) -> bool | None:
    """Does Windows know of a thing with this name in the window in front? None: it can't be asked."""
    if sys.platform != "win32":
        return None
    try:
        from alice.modes import drive
        from alice.tools import named

        front = drive._window_at(None)
        if front is None:
            return None
        edges = (screen.left, screen.top, screen.left + screen.width, screen.top + screen.height)
        return any(named.called(want, t.name) > 0 for t in named._asks()._in(front[0], want, edges))
    except Exception:  # noqa: BLE001 - no UI Automation here
        return None


def in_front() -> int:
    from alice.modes import drive

    found = drive._window_at(None)
    return 0 if found is None else found[0]


def front_part(screen: Region) -> Region:
    """The part of the screen the window in front takes."""
    from alice.safety import privacy

    windows = privacy.visible_windows() or []
    front = next((w for w in windows if w.handle and w.handle == in_front()), None)
    if front is None or not front.rect:
        return screen
    left, top = max(screen.left, front.rect[0]), max(screen.top, front.rect[1])
    right = min(screen.left + screen.width, front.rect[2])
    bottom = min(screen.top + screen.height, front.rect[3])
    return Region(left, top, right - left, bottom - top) if right - left > 20 and bottom - top > 20 else screen


def in_picture(want: str, screen: Region) -> bool | None:
    """The same by reading the picture. None: nothing here reads pictures."""
    from alice.reflex.close_up import capture
    from alice.reflex.perceive import ocr_available, ocr_image
    from alice.tools.named import called

    if not ocr_available()[0]:
        return None
    try:
        return any(called(want, line) > 0 for line, _box in ocr_image(capture(front_part(screen))))
    except Exception:  # noqa: BLE001 - one bad reading: the next one may work
        return None


class Finder:
    """Looks for one name again and again, reading the picture only now and then."""

    def __init__(self, want: str, screen: Region):
        self.want, self.screen = want, screen
        self._read_at = time.monotonic()  # the picture is read only when asking has found nothing for a while
        self._read: bool | None = None

    def __call__(self) -> bool | None:
        from alice.reflex.observers import foreground_title

        if titled(self.want, foreground_title()):
            return True
        found = in_window(self.want, self.screen)
        if found:
            return True
        if found is None or time.monotonic() - self._read_at >= READS:
            if self._read is None or time.monotonic() - self._read_at >= READS:
                self._read = in_picture(self.want, self.screen)
                self._read_at = time.monotonic()
        return found if self._read is None else self._read


def rest_until(picture: Callable[[], Any], before: Any, end: float, pause: Callable[[float], None],
               quiet: float = QUIET, starts: float = STARTS, by: Callable[[], float] = time.monotonic) -> bool | None:
    """Until the screen stands still. `before`: from before the last input, so that a page that has not begun to load is not
    taken for one that has loaded. What goes on changing in one place, a video or a spinning ring, is not waited for."""
    from alice.tools.hands import differences, parts

    last = picture()
    if last is None:
        return None
    began = calm = by()
    started = before is None or before.size != last.size or bool(differences(before, last))
    hot: dict[tuple[int, int], int] = {}
    while True:
        now = by()
        if now - calm >= quiet and (started or now - began >= starts):
            return True
        if now >= end:
            return False
        pause(EVERY)
        img = picture()
        if img is None:
            return None
        if img.size != last.size:
            calm, started = by(), True
        else:
            gw, gh = parts(img.size)
            for left, top, right, bottom in differences(last, img):
                started = True
                cells = [(x, y) for x in range(round(left * gw), round(right * gw)) for y in range(round(top * gh), round(bottom * gh))]
                if any(hot.get(c, 0) < MOVES for c in cells):
                    calm = by()
                for x, y in cells:  # the next picture of a video moves a little further
                    for near in ((x, y), (x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                        hot[near] = hot.get(near, 0) + 1
        last = img


def wait(kind: str, want: str, screen: Region, picture: Callable[[], Any], before: Any, seconds: float,
         pause: Callable[[float], None], find: Callable[[], bool | None] | None = None) -> bool | None:
    """True: it is so. False: it was not so in time. None: it can't be told here. `pause` ends the wait by raising."""
    from alice.tools.hands import differences

    began = time.monotonic()
    end = began + seconds
    if kind == STILL:
        return rest_until(picture, before, end, pause)
    if kind == CHANGE:
        before = before if before is not None else picture()
        if before is None:
            return None
        while True:
            now = picture()
            if now is None:
                return None
            if now.size != before.size or differences(before, now):
                rest_until(picture, None, min(end, time.monotonic() + AT_REST), pause, 0.15)
                return True
            if time.monotonic() >= end:
                return False
            pause(EVERY)
    find = find or Finder(want, screen)
    first = seen = False
    while True:
        found = find()
        if found is None and time.monotonic() - began > 2 * READS:
            return None
        if kind == THERE and found:
            if first:  # it has just come: where it is now, it may still move to its place
                rest_until(picture, None, min(end, time.monotonic() + AT_REST), pause, 0.15)
            return True
        if kind == GONE and found is False and (seen or time.monotonic() - began >= AT_REST):  # it may not have come yet
            return True
        first, seen = True, seen or bool(found)
        if time.monotonic() >= end:
            return False
        pause(EVERY)


def told(kind: str, want: str, waited: float, came: bool | None) -> str:
    what = {THERE: f'"{want[:60]}" did not come', GONE: f'"{want[:60]}" is still there', CHANGE: "nothing on the screen changed"}[kind]
    if came is None:
        what = "it can't be told here whether that is so" if kind in (THERE, GONE) else "there is no picture of this screen"
    return f"NOT RUN any further: waited {waited:.1f} s, and {what}. Look at the newest picture and go on from there."
