"""One step at the place a live model points at, without another model in between.

A live model sees the screen and knows where the thing is. `reflex` used to take only its name: the whole window was read,
the name was looked for, and when it wasn't found ("black" where the button is called "Siyah", an icon, the 201st element of
a web page) a decision model on the network was asked, step after step. On the user's PC one click took 7 to 38 s that way,
"press the down arrow" took 14 s, and the wrong thing was clicked.

Here the model gives the point with the name. What Windows says is at that point is compared with the name:

- it is that thing, or nothing there tells its name (a canvas, a game): it is clicked;
- it is another thing, but the one named lies right beside the point: that one is clicked;
- it is another thing and the named one isn't near: the point counts, as names differ from language to language, and the
  answer says what was there. A window's close button is never clicked by mistake.

Keys and text need no search at all: they are sent. Everything goes out through alice/tools/hands.py, so the mode, "ask
before each step", the safety gate, Stop, the user's own hand and voice hold here as for every other input.
"""

from __future__ import annotations

import re
import sys
import time
from typing import Any, Callable

from alice.reflex.target import norm, parse, same_word, tokens
from alice.tools import hands
from alice.tools.base import ToolContext, ToolError, ToolResult
from alice.tools.hands import HOVER, LITTLE, NOT_SEEN, SEE, Step, drives, picture, places, what_changed

REACT = 1.0  # s at most for the first sign that a click did something: a page takes a moment
NEAR = ((0, -14), (0, 14), (-16, 0), (16, 0), (0, -28), (0, 28), (-34, 0), (34, 0), (-26, -22), (26, -22), (-26, 22), (26, 22))
CLICK_REACH = 40.0  # thousandths of the screen: how far from the point the thing with that name is still the one to click
SCROLL = 6  # notches: about a screenful less a few lines
LOOK_NEAR = 0.35  # s at most for looking round a point

NOT_DONE = "NOT DONE"  # alice/voice/deeds.py knows a step that failed by it

POINT_AT_IT = (f"RESULT: {NOT_DONE}. You see the screen: call reflex again with at=[y, x], the middle of the thing in the newest "
               "picture, one click for each call; to press keys give keys, to type give text; for dragging or a game use hands, for a drawing sketch. Don't tell the user that it is done.")
WHICH = (f"RESULT: {NOT_DONE}: nothing was clicked, as several things have that name. You see which one they mean: call reflex again "
         "with at=[y, x] on it. Only if you can't tell either, ask them.")

NOTHING_MOVED = (f"RESULT: {NOT_SEEN}: it was sent, but nothing on the screen changed. It may be at its end already, or the pointer is over "
                 "something that doesn't scroll: look at the picture, and use hands with a scroll step over the right place.")

# Two things that often stand side by side and are each other's opposite. "Sonraki videoya geç" with a point on "Önceki video" was
# clicked and came back as sent, and the user heard "geçtim".
_OPPOSITES = [(re.compile(a), re.compile(b)) for a, b in (
    (r"\b(sonraki|next|ileri|forward)\w*\b", r"\b(onceki|previous|prev|geri|back)\w*\b"),
    (r"\b(kabul|accept|allow|izin ver|onayla)\w*\b", r"\b(reddet|decline|reject|deny|engelle|block|iptal|cancel)\w*\b"),
    (r"\b(buyut|yakinlastir|zoom in|artir|increase)\w*\b", r"\b(kucult|uzaklastir|zoom out|azalt|decrease)\w*\b"),
    (r"\b(geri al|undo)\w*\b", r"\b(yinele|redo)\w*\b"),
    (r"\b(begenme|dislike)\w*\b", r"\b(begen(?!me)|like)\w*\b"),
    (r"\b(kaydetme|don.?t save)\w*\b", r"\b(kaydet(?!me)|(?<!don't )(?<!don’t )save)\w*\b"))]
_SCROLLS = re.compile(r"\b(kaydir\w*|scroll\w*)\b")
_UP = re.compile(r"\b(yukari\w*|up|page ?up)\b")
_PLAYS = re.compile(r"\b(oynat\w*|duraklat\w*|play|pause|resume)\b")

_PRESS = re.compile(r"\b(press\w*|hit|tap|spam\w*|tus\w*|ok tus\w*|bas|basar\w*|basip|basmaya|tusla\w*)\b")
_DOUBLE = re.compile(r"\b(double[- ]?click\w*|cift tikla\w*|iki kere tikla\w*)\b")
_RIGHT = re.compile(r"\b(right[- ]?click\w*|sag tikla\w*|sag tus\w*)\b")

Under = tuple[str, str, tuple[int, int, int, int]]


def under(x: int, y: int, up: int = 4) -> list[Under]:
    """(name, role, rectangle) of what is at the point, then of what holds it. Empty where the app or the system doesn't
    say. Only as far up as things are still controls: a page or a window holds everything and says nothing."""
    if sys.platform != "win32":
        return []
    out: list[Under] = []
    try:
        from pywinauto import Desktop

        el = Desktop(backend="uia").from_point(x, y).element_info
        for _ in range(up):
            role = str(el.control_type or "")
            if role in ("Window", "Document", "Pane") and out:
                break
            r = el.rectangle
            out.append((str(el.name or "").strip()[:120], role, (r.left, r.top, r.right, r.bottom)))
            if role in ("Window", "Document", "Pane") or el.parent is None:
                break
            el = el.parent
    except Exception:  # noqa: BLE001 - nothing readable there
        pass
    return out


def wanted(goal: str) -> tuple[str, ...]:
    """The words that should be on the thing itself; () when the goal names nothing."""
    quoted = [m for pair in re.findall(r"\"([^\"]{1,120})\"|“([^”]{1,120})”|''([^']{1,120})''", goal or "") for m in pair if m]
    if quoted:
        return tuple(tokens(quoted[0]))
    spec = parse(goal)
    return () if spec is None else tuple(spec.exact.split()) or spec.name


def is_it(want: tuple[str, ...], chain: list[Under]) -> Under | None:
    """The one of these that has the name."""
    for row in chain:
        have = tokens(row[0])
        if have and all(any(same_word(w, h) for h in have) for w in want):
            return row
    return None


def opposite(goal: str, name: str) -> str:
    """The word of the goal whose opposite this thing is ("" = it isn't)."""
    said, there = norm(goal), norm(name)
    for one, other in _OPPOSITES:
        for a, b in ((one, other), (other, one)):
            if (word := a.search(said)) and not b.search(said) and b.search(there) and not a.search(there):
                return word.group(0)
    return ""


def _call(row: Under) -> str:
    return f"'{row[0][:70]}'" + (f" ({row[1]})" if row[1] else "")


def _inside(row: Under, x: int, y: int) -> tuple[int, int]:
    """Where to click it: the point itself if it lies well inside, else its middle."""
    left, top, right, bottom = row[2]
    if left + 2 <= x <= right - 3 and top + 2 <= y <= bottom - 3:
        return x, y
    return (left + right) // 2, (top + bottom) // 2


def settle_on(goal: str, x: int, y: int, on: Any, screen: tuple[float, float, float, float] | None = None) -> tuple[int, int, str, bool]:
    """(x, y, what is there, whether it is the thing named). `on(x, y)`: is this point on the screen the model saw?
    `screen`: its edges."""
    from alice.reflex.observers import is_window_chrome

    from alice.tools.named import beside

    want, chain = wanted(goal), under(x, y)
    named = next((r for r in chain if r[0] and r[1] not in ("Window", "Document", "Pane")), None)
    if named is not None and (word := opposite(goal, named[0])):
        one = beside(word, x, y, screen, CLICK_REACH, only=True) if screen is not None else None
        if one is None or opposite(goal, one.name):
            raise ToolError(f"{NOT_DONE}: at that point is {_call(named)}, the opposite of what you want. Nothing was clicked. Look at the "
                            "newest picture and give the right point.")
        return round((one.rect[0] + one.rect[2]) / 2), round((one.rect[1] + one.rect[3]) / 2), f"'{one.name[:70]}'", True
    if not want or named is None:
        return x, y, _call(named) if named is not None else "", False
    hit = is_it(want, chain)
    if hit is not None:
        return *_inside(hit, x, y), _call(hit), True
    end = time.monotonic() + LOOK_NEAR
    for dx, dy in NEAR:
        if time.monotonic() > end:
            break
        if on(x + dx, y + dy) and (hit := is_it(want, under(x + dx, y + dy))) is not None:
            return *_inside(hit, x + dx, y + dy), _call(hit), True
    # On a wide screen the thing next door is further away than that. What was written between quotes and is only once in the
    # window is meant wherever it is: in Paint "Fırça" was given with a point on the rubber.
    quoted = re.search(r"[\"“]([^\"“”]{1,120})[\"”]", goal)
    one = beside(quoted[1], x, y, screen, CLICK_REACH, only=True) if quoted and screen is not None else None
    if one is not None:
        mid = round((one.rect[0] + one.rect[2]) / 2), round((one.rect[1] + one.rect[3]) / 2)
        if on(*mid) and (hit := is_it(want, under(*mid))) is not None:  # it can really be seen there
            return *mid, _call(hit), True
    if is_window_chrome(named[1], named[0], goal):
        raise ToolError(f"{NOT_DONE}: at that point is {_call(named)} of the window, not what you named. Nothing was clicked. "
                        "Look at the newest picture and give the right point.")
    return x, y, _call(named), False


def watch_for_it() -> Callable[[], bool | None] | None:
    """Look at the screen now; called after an input, the answer says whether it changed anything. None: it can't be told."""
    try:
        _screen, monitor = hands.the_screen()
        earlier = picture(monitor)
        before = picture(monitor)
    except Exception:  # noqa: BLE001 - no picture of this screen: the input is worth more than its proof
        return None
    return None if before is None else lambda: what_changed(monitor, earlier, before, hands.REACT)


# ------------------------------------------------------------------ the step
def direct(goal: str, at: Any, text: str, keys: list[str] | None, press_first: list[str] | None, sees: bool) -> bool:
    """Can this call be done as it is, with nothing left to find? With a point, and for keys and text alone. Of a model that
    doesn't see the screen (`sees`) only keys that the goal itself says to press: there `keys` are options for the search."""
    if at not in (None, [], ""):
        return True
    if not (text or keys or press_first):
        return False
    if sees:
        return True
    said = norm(re.sub(r"\"[^\"]*\"", " ", goal))
    return bool(keys) and not text and bool(_PRESS.search(said)) and parse(goal) is None and not re.search(r"\b(then|sonra|ardindan)\b", said)


def _point(at: Any) -> list[float]:
    if isinstance(at, str):
        at = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", at)]
    if isinstance(at, (list, tuple)) and at and isinstance(at[0], (list, tuple)):
        at = at[0]
    try:
        p = [float(v) for v in at]
    except (TypeError, ValueError):
        p = []
    if len(p) == 4 and p[2] >= p[0] and p[3] >= p[1]:  # a box, as vision models give them: its middle
        p = [(p[0] + p[2]) / 2, (p[1] + p[3]) / 2]
    if len(p) != 2 or not all(0 <= v <= 1000 for v in p):
        raise ToolError("at is one point [y, x], each 0-1000 of the newest picture, y first")
    return p


def run(ctx: ToolContext, goal: str, at: Any = None, text: str = "", keys: list[str] | None = None,
        press_first: list[str] | None = None, hold_seconds: float | None = None, title: str = "") -> ToolResult:
    """Click the point, then press, type and press again: whichever of them were given, in this order."""
    from alice.agent import CLICK_DONE
    from alice.modes import dry_run
    from alice.modes.policy import current_mode, guard

    guard(ctx, "reflex", "run")
    if title and current_mode(ctx) == "drive" and not dry_run.active(ctx):
        from alice.reflex.observers import foreground_title
        from alice.tools.desktop import focus_window

        if norm(title) not in norm(foreground_title()):
            focus_window(title)
    screen, monitor = hands.the_screen()
    tool, planned = hands.Hands(), dry_run.active(ctx)
    said = norm(goal)
    here, known, did, notes = "", False, [], []
    earlier = before = None
    spot: tuple[int, int] | None = None
    if at not in (None, [], ""):
        y, x = _point(at)
        px, py = screen.point(y, x)
        if _SCROLLS.search(said) and not text and not press_first and not re.search(r"\b(tikla\w*|click\w*)\b", said):
            # It gives the place to scroll at. A click there first stopped the video the user was watching
            up = bool(_UP.search(said)) or any(norm(str(k)).replace(" ", "") in ("up", "pageup") for k in keys or [])
            return tool._run(ctx, [Step("scroll", [(px, py)], amount=-SCROLL if up else SCROLL, said=1)], screen, monitor)
        px, py, here, known = settle_on(goal, px, py, screen.holds,
                                          (screen.left, screen.top, screen.left + screen.width, screen.top + screen.height))
        spot = (px, py)
        do = "double_click" if _DOUBLE.search(said) else "right_click" if _RIGHT.search(said) else "click"
        if not planned:
            if drives(ctx):  # what lights up under the pointer is not what the click did
                tool._run(ctx, [Step("move", [spot], said=1)], screen, monitor, judge=False)
                time.sleep(HOVER)
            # Both from now: a button that lit up under the pointer would count as something that moves by itself
            earlier, before = picture(monitor), picture(monitor)
        res = tool._run(ctx, [Step(do, [spot], seconds=hold_seconds, said=1)], screen, monitor, judge=False)
        if planned or "not sent" in res.text or not res.text.startswith("done:"):
            return res  # a preview, or the user said no to this step
        did.append(f"{do.replace('_', ' ')} on {here or 'the point'}")
        if do == "click" and _PLAYS.search(said):
            ctx.state["played_at"] = time.monotonic()  # alice/tools/extras.py: the play key right after it would undo it
    rest: list[Step] = [Step("key", keys=[str(k)], said=0) for k in press_first or [] if str(k).strip()]
    if text:
        rest.append(Step("type", text=str(text).replace("\r\n", "\n")))
    pressed = [k for combo in keys or [] for k in str(combo).split()]
    if pressed:
        rest.append(Step("key", keys=pressed, seconds=hold_seconds))
    changed: bool | str | None = None
    if rest:
        if spot is not None:
            time.sleep(0.12)  # the field takes the keyboard
        elif not planned:
            earlier, before = picture(monitor), picture(monitor)
        res = tool._run(ctx, rest, screen, monitor, judge=False)
        if planned or not res.text.startswith("done:"):
            return res
        did += [s.describe() for s in rest]
    changed = what_changed(monitor, earlier, before, REACT, places(screen, [Step("click", [spot])]) if spot is not None else ())
    line = "done: " + ", then ".join(did)
    if here and not known and wanted(goal):
        notes.append(f"What is at that point is called {here}. If that is not what they meant, the picture shows it: put it right.")
    if changed:
        single = spot is not None and known and not rest and changed != LITTLE
        notes.append(CLICK_DONE if single else "RESULT: sent, and the screen changed. Look at the picture that comes with this: does it show "
                     "what they asked for? Only this was done; if more is left, take the next step.")
    elif changed is None:
        notes.append(SEE)
    else:
        notes.append(f"RESULT: {NOT_SEEN}: it was sent, and no change on the screen was measured. The picture decides: if it shows "
                     "what they asked for, it is done, and say so. If it doesn't, it did not work: try another point or another way, and don't say it is done.")
    return ToolResult("\n".join([line, *notes]))
