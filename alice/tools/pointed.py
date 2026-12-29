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

from alice.reflex.target import also_called, norm, parse, same_word, tokens
from alice.tools import hands, screens, stale, typed, why
from alice.tools.base import ToolContext, ToolError, ToolResult
from alice.tools.hands import HOVER, LITTLE, NOT_SEEN, SEE, Step, drives, picture, places, what_changed

REACT = 1.0  # s at most for the first sign that a click did something: a page takes a moment
NEAR = ((0, -14), (0, 14), (-16, 0), (16, 0), (0, -28), (0, 28), (-34, 0), (34, 0), (-26, -22), (26, -22), (-26, 22), (26, 22))
CLICK_REACH = 40.0  # thousandths of the screen: how far from the point the thing with that name is still the one to click
SCROLL = 6  # notches: about a screenful less a few lines
WAKES = 1.0  # s a browser that names nothing yet gets to begin with it
SECOND = 0.3  # s it gets to say what is at a point it has just been asked about for the first time
LOOK_NEAR = 0.35  # s at most for looking round a point

NOT_DONE = "NOT DONE"  # alice/voice/deeds.py knows a step that failed by it

POINT_AT_IT = (f"RESULT: {NOT_DONE}. You see the screen: call reflex again with at=[y, x], the middle of the thing in the newest "
               "picture, one click for each call; to press keys give keys, to type give text; for dragging or a game use hands, for a drawing sketch. Don't tell the user that it is done.")
WHICH = (f"RESULT: {NOT_DONE}: nothing was clicked, as several things have that name. You see which one they mean: call reflex again "
         "with at=[y, x] on it. Only if you can't tell either, ask them.")

NOTHING_MOVED = (f"RESULT: {NOT_SEEN}: it was sent, but nothing on the screen changed. It may be at its end already, or the pointer is over "
                 "something that doesn't scroll: look at the picture, and use hands with a scroll step over the right place.")

_SCROLLS = re.compile(r"\b(kaydir\w*|scroll\w*)\b")
_UP = re.compile(r"\b(yukari\w*|up|page ?up)\b")

_PRESS = re.compile(r"\b(press\w*|hit|tap|spam\w*|tus\w*|ok tus\w*|bas|basar\w*|basip|basmaya|tusla\w*)\b")
_DOUBLE = re.compile(r"\b(double[- ]?click\w*|cift tikla\w*|iki kere tikla\w*)\b")
_RIGHT = re.compile(r"\b(right[- ]?click\w*|sag tikla\w*|sag tus\w*)\b")
_AGAIN = re.compile(r"\b(tekrar|yeniden|bir daha|again|once more)\b")
_ONWARD = re.compile(r"\b(ileri|geri|sonraki|onceki|arti|eksi|arttir\w*|azalt\w*|artir\w*|next|prev\w*|back|forward|plus|minus|more|less|zoom\w*|ses\w*|volume)\b|[<>+‹›«»→←]")
_ROW = re.compile(r"\b(satir\w*|row|line|yanindaki|karsisindaki|hizasindaki|next to|beside)\b")
_HOVER = re.compile(r"\b(hover\w*|uzerine gel\w*|uzerinde (dur|bekle)\w*|(mouse|pointer|cursor) over)\b")
_CLICK = re.compile(r"\b(tikla\w*|\w*click\w*|bas|basar\w*|basip|press\w*|sec|secer\w*|secip|ac|acar\w*|acip|select\w*|choose|open)\b")

Under = tuple[str, str, tuple[int, int, int, int]]
Edges = tuple[float, float, float, float]  # of the screen: left, top, right, bottom
# Small things that stand side by side: here the next one is easily hit. A page, a list or a picture is no such thing.
CONTROLS = frozenset({"Button", "SplitButton", "MenuItem", "TabItem", "ListItem", "CheckBox", "RadioButton", "Hyperlink", "TreeItem", "DataItem", "ComboBox"})
ROW_REACH = 150.0  # thousandths of the screen: rows that move on, and a name at the far left of its button
# What holds other things: its name is not that of the line at the point ("Görünüm" was read for each line of that menu)
HOLDERS = frozenset({"Window", "Document", "Pane", "Menu", "MenuBar", "List", "ToolBar", "Tree", "Tab", "Table", "DataGrid", "TitleBar"})
FIT_REACH = 80.0  # thousandths of the screen round the point
BETTER = 0.25  # so much better a neighbour's name must fit


class Ask(Exception):
    """Nothing was clicked: the thing at the point is called something else, or is a small one nothing tells the name of. The
    model gets a close-up and decides."""


def small(goal: str) -> bool:
    """Does the goal speak of a button or an icon? A point a little off is then beside it, and not on it."""
    from alice.reflex import target as t

    said = tokens(re.sub(r"[\"“][^\"“”]*[\"”]", " ", goal or ""))
    return any(re.match(r"(tus(u|una|unu|a)?|key)$", w) for w in said) or any(rx.match(w) for kind, rx in t._KINDS if kind in ("button", "icon") for w in said)


def under_awake(x: int, y: int) -> list[Under]:
    """`under`, for the point of a click. A browser begins to name its things only when it is asked for the first time, and answers
    that one with an empty pane: the first click in a page was taken for one on something without a name. And to the first question
    about a point it often says "the page", and what is really there 50 ms later: the arrow before the one that was meant was pressed."""
    chain = under(x, y)
    began = time.monotonic()
    while (not chain or chain[0][1] in ("Pane", "Document", "")) and _browser(x, y):
        if time.monotonic() - began >= (SECOND if any(r[0] for r in chain) else WAKES):
            break
        time.sleep(0.03)
        chain = under(x, y)
    return chain


def _browser(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    u32, buf = ctypes.windll.user32, ctypes.create_unicode_buffer(64)
    u32.WindowFromPoint.restype = wintypes.HWND
    u32.GetClassNameW(wintypes.HWND(u32.WindowFromPoint(wintypes.POINT(int(x), int(y)))), buf, 64)
    return buf.value.startswith(("Chrome_", "Mozilla"))


def under(x: int, y: int, up: int = 4) -> list[Under]:
    """(name, role, rectangle) of what is at the point, then of what holds it. Empty where the app or the system doesn't
    say. Only as far up as things are still controls: a page or a window holds everything and says nothing."""
    if sys.platform != "win32":
        return []
    out: list[Under] = []
    try:
        from alice import uia

        uia.ready()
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


def _number(goal: str) -> tuple[str, ...]:
    """"Press 4": the one number in it."""
    found = [w for w in tokens(goal) if w.isdigit()]
    return tuple(found) if len(found) == 1 else ()


def is_it(want: tuple[str, ...], chain: list[Under]) -> Under | None:
    """The one of these that has the name."""
    numbers = [w for w in want if w.isdigit()]
    if len(numbers) == 1 and chain and tokens(chain[0][0]) == numbers:  # "the digit 7", "7 rakamı": the key says only 7
        return chain[0]
    for row in chain:
        have = tokens(row[0])
        if have and all(any(same_word(w, h) for h in have) for w in want):
            return row
    other = also_called(" ".join(want))
    return next((row for row in chain if row[1] in CONTROLS and " ".join(tokens(row[0])) in other), None) if other else None


def _same(a: str, b: str) -> bool:
    return same_word(a, b) or same_word(b, a)


def meant_words(goal: str) -> list[str]:
    """The words of a goal without quotes that may be on the thing: without the verb, the kind of thing and the small words."""
    from alice.reflex import target as t

    return [w for w in dict.fromkeys(tokens(goal)) if len(w) >= 3 and w not in t._FILLER and not t._TR_VERB.match(w) and not t._EN_VERB.match(w)
            and not _PRESS.search(w) and not any(rx.match(w) for _kind, rx in t._KINDS if _kind in ("button", "icon", "field"))]


def fit(words: list[str], name: str) -> float:
    """How well a name fits these words, 0-1: what it has of them, and what it has besides."""
    have = tokens(name)
    hits = sum(any(_same(w, h) for h in have) for w in words)
    return 2 * hits / (len(words) + len(have)) if hits else 0.0


def fitter(goal: str, row: Under, x: int, y: int, screen: Edges) -> Any:
    """What stands near and fits the goal's words better than what the point is on: the arrow for the next one, not the one
    beside it for the one before. None: nothing does, or the point is on something that fits."""
    from alice.tools.named import having

    words = meant_words(goal)
    have = tokens(row[0])
    if not words or row[1] not in CONTROLS or all(any(_same(w, h) for w in words) for h in have):
        return None
    mine = fit(words, row[0])
    raw = [w for w in re.findall(r"[^\W_]+", goal) if norm(w) in words]  # as it is written: Windows doesn't take "o" for "ö"
    best = max(having(raw, x, y, screen, FIT_REACH), key=lambda t: fit(words, t.name), default=None)
    return best if best is not None and fit(words, best.name) >= mine + BETTER else None


def _call(row: Under) -> str:
    return f"'{row[0][:70]}'" + (f" ({row[1]})" if row[1] else "")


def _inside(row: Under, x: int, y: int) -> tuple[int, int]:
    """Where to click it: the point itself if it lies well inside, else its middle."""
    left, top, right, bottom = row[2]
    if left + 2 <= x <= right - 3 and top + 2 <= y <= bottom - 3:
        return x, y
    return (left + right) // 2, (top + bottom) // 2


def _in_its_row(goal: str, named: Under, x: int, y: int, screen: Edges) -> tuple[int, int] | None:
    """"The Open button in the row of Flights": every row has one, so the button of that name in line with the words of the row."""
    if not _ROW.search(norm(goal)):
        return None
    from alice.tools.named import having

    name, said = tokens(named[0]), tokens(goal)
    if not name or not all(n in said for n in name):
        return None
    words = [w for w in meant_words(goal) if w not in name and not _ROW.search(w)]
    if not words:
        return None
    # As they are written: the search in the program itself takes "Aç" and "ac" for two names
    written = [w for w in re.findall(r"[^\W_]+", goal) if norm(w) in words]
    found = having([max(written, key=len, default=words[0]), named[0]], x, y, screen, ROW_REACH)
    rows = [t for t in found if all(any(_same(w, h) for h in tokens(t.name)) for w in words)]
    here = [t for t in found if tokens(t.name) == name]
    lines = {round((t.rect[1] + t.rect[3]) / 2) for t in rows if t.rect[3] - t.rect[1] < 3 * max(1, named[2][3] - named[2][1])}
    best = [((b.rect[0] + b.rect[2]) / 2, (b.rect[1] + b.rect[3]) / 2) for b in here if any(b.rect[1] <= m < b.rect[3] for m in lines)]
    spots = {(round(px), round(py)) for px, py in best}
    if not spots or len({py for _px, py in spots}) > 1:  # the words are in two rows: only a look can tell
        return None
    return min(spots, key=lambda p: abs(p[0] - x))


def settle_on(goal: str, x: int, y: int, on: Any, screen: Edges | None = None, seen: Any = ()) -> tuple[int, int, str, bool]:
    """(x, y, what is there, whether it is the thing named). `on(x, y)`: is this point on the screen the model saw?
    `screen`: its edges. `seen`: (what is there, what it was
    called) of the places it was shown in a close-up already."""
    from alice.reflex.observers import is_window_chrome
    from alice.tools.named import beside

    quoted = next(iter(re.findall(r"[\"“]([^\"“”]{1,120})[\"”]", goal)), "")
    want, chain = tuple(tokens(quoted)) or wanted(goal) or _number(goal), under_awake(x, y)
    # "✂️", or a sign of an icon font: a name that no words can be compared with is none
    named = next((r for r in chain if any(c.isalnum() for c in r[0]) and r[1] not in HOLDERS), None)
    if named is None:
        # The gap beside a thing: the one of that name, if there is only one. The nearest of several was the button of the next row,
        # and which row is meant only a look can tell.
        one = beside(quoted, x, y, screen, CLICK_REACH, only=True, alone=True) if quoted and not small(goal) and screen is not None else None
        if one is not None:
            mid = round((one.rect[0] + one.rect[2]) / 2), round((one.rect[1] + one.rect[3]) / 2)
            if on(*mid):
                return *mid, f"'{one.name[:70]}'", True
        # In the picture of a whole wide screen a live model takes one small icon for another: 5 of 24 right, 24 of 24 in a close-up
        line = bool(chain) and chain[0][1] == "MenuItem"  # of a menu that keeps its names to itself: 25 px high, the next one right below
        if (small(goal) or line) and ("", norm(quoted or goal)) not in seen:
            raise Ask(("", norm(quoted or goal)), "")
        return x, y, "", False
    if screen is not None and named[1] in CONTROLS and (row := _in_its_row(goal, named, x, y, screen)) is not None and on(*row):
        return *row, _call(named), True
    hit = is_it(want, chain) if want else None
    if hit is not None:
        return *_inside(hit, x, y), _call(hit), True
    if want:
        end = time.monotonic() + LOOK_NEAR
        for dx, dy in NEAR:
            if time.monotonic() > end:
                break
            if on(x + dx, y + dy) and (hit := is_it(want, under(x + dx, y + dy))) is not None:
                return *_inside(hit, x + dx, y + dy), _call(hit), True
    # On a wide screen the thing next door is further away than that. A name that is only once in the window is meant wherever
    # it is, and without a name the one whose words fit better.
    one = None
    if screen is not None:
        one = beside(quoted, x, y, screen, CLICK_REACH, only=True) if quoted else fitter(goal, named, x, y, screen)
        for name in also_called(quoted) if one is None else ():
            one = one or beside(name, x, y, screen, CLICK_REACH, alone=True)
    if one is not None:
        mid = round((one.rect[0] + one.rect[2]) / 2), round((one.rect[1] + one.rect[3]) / 2)
        if on(*mid) and any(r[0] and (r[0] in one.name or one.name in r[0]) for r in under_awake(*mid)):  # it can really be seen there
            return *mid, f"'{one.name[:70]}'", True
    if is_window_chrome(named[1], named[0], goal):
        raise why.Failed(f"{NOT_DONE}: at that point is {_call(named)} of the window, not what you named. Nothing was clicked. "
                         "Look at the newest picture and give the right point.", why.WRONG_TARGET)
    if quoted and named[1] in CONTROLS and (named[0], norm(quoted)) not in seen:
        raise Ask((named[0], norm(quoted)), _call(named))
    return x, y, _call(named), False


def watch_for_it() -> Callable[[], bool | None] | None:
    """Look at the screen now; called after an input, the answer says whether it changed anything. None: it can't be told."""
    try:
        _screen, monitor = hands.the_screen()
        earlier = picture(monitor)
        before = picture(monitor)
    except Exception:  # noqa: BLE001 - no picture of this screen: the input is worth more than its proof
        return None
    return None if before is None else lambda: (None if (c := what_changed(monitor, earlier, before, hands.REACT)) is None else bool(c))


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


WHOLE = "Every point is one of the whole screen picture, never of a close-up."
WIDER = 2.3  # times the part round a point: the second look for a thing that wasn't there
EYE_FOR = 30.0  # s in which the place of a thing found by its look still counts
IN_FLIGHT = 12.0  # s after a press in which another one of the same thing is asked about
_LINE = {"sec", "secenegini", "secenegine", "secenegi", "tikla", "bas", "ac", "kapat", "menusunden", "menusundeki", "altindaki", "altindan", "icindeki", "maddesini",
         "maddesine", "satirini"}
_MORE = re.compile(r"\b(ve|sonra|ardindan|kere|kez|defa)\b|[,;?]")
REQUEST_FOR = 120.0  # s: what they asked for is told anew with each step
KEYS_FOR = 30.0  # s between two keys of one code
KEYS_MOST = 12  # clicks in one call that are looked up by name first
FEW = 3  # clicks by bare points: more of them at once are a game or a pattern
EYE_GAP = 0.4  # s: a model needs longer than this for its next answer
ANSWERS = 20.0  # s in which a point is the answer to the close-up of the same step
FOLLOWS = 2  # times a thing that moves on is followed before the model is to look again
SETTLES = 0.1  # s for an app to know the new places of its things by name, when the screen shows them already


def _follow(ctx: ToolContext, goal: str, went: tuple[int, int] | str, spot: tuple[int, int], pointed_at: tuple[int, int], known: bool,
            screen: Any, edges: Edges) -> tuple[tuple[int, int], str, bool] | None:
    """(where to click now, what is there, whether it is the thing named) for a thing that has moved since the picture; None: `spot` is right."""
    by_name = known and max(abs(spot[0] - pointed_at[0]), abs(spot[1] - pointed_at[1])) > stale.PATCH  # found further off, where it is now
    if isinstance(went, str):
        if by_name:
            return None
        raise why.Failed(stale.told(went, 1, 1), why.CHANGED)
    try:
        x, y, here, named = settle_on(goal, *went, screen.holds, edges, ctx.state.get("shown_names") or ())
    except Ask:
        x, y, here, named = *went, "", False
    if known and not named:  # the name is where it is going to click, and not where the picture would have it
        return None
    return None if max(abs(x - spot[0]), abs(y - spot[1])) <= SAME // 3 else ((x, y), here, named)


def _agree(ctx: ToolContext, goal: str, went: tuple[int, int], spot: tuple[int, int], known: bool, screen: Any, edges: Edges) -> bool:
    """Is the thing named where the screen shows that it has gone to? Else the app may still name what stood there before the row moved."""
    if not known or max(abs(went[0] - spot[0]), abs(went[1] - spot[1])) <= SAME:
        return True
    try:
        return settle_on(goal, *went, screen.holds, edges, ctx.state.get("shown_names") or ())[3]
    except Ask:
        return False


CLOSE = "The close-up with this"  # alice/voice/one_model.py knows by it that there is one
AGAIN = 6.0  # s: the same click after an unclear one
SAME = 15  # px: the same place


def _ask(ctx: ToolContext, screen: Any, x: int, y: int, pair: tuple[str, str], called: str, goal: str, at: Any = None) -> ToolResult:
    """`at`: the point as the model gave it (None: in a close-up)."""
    from alice.reflex import close_up

    ctx.state["shown_names"] = [*(ctx.state.get("shown_names") or [])[-5:], pair]
    shown = close_up.show_point(ctx, screen, x, y)
    if shown:  # two steps of one answer can each be asked about: the close-up belongs to its own
        ctx.state.setdefault("asked_about", {})[tuple(tokens(goal))] = (at, bool(called), close_up.last(ctx), time.monotonic())
        if not called:
            return ToolResult(f"{NOT_DONE}, nothing was clicked yet: nothing tells what is at that point, and what you named was not recognised near it. "
                              f"{CLOSE} shows the place, the pink ring is your point. Send the call again with a better point, and say in goal how the thing "
                              f"looks: its colour, its shape, what stands beside it. {WHOLE}")
    there = f"at that point is {called}, and nothing" if called else "nothing tells what is at that point, and nothing near it"
    return ToolResult(f"{NOT_DONE}, nothing was clicked yet: {there} with the name you gave can be found."
                      + (f" {CLOSE} shows the place, the pink ring is your point." if shown else "")
                      + " If it is the right thing after all (its name may be in another language), send the same call again. If not, give the "
                        f"right place. {WHOLE}")


def _eye(ctx: ToolContext, goal: str, screen: Any, x: int, y: int) -> tuple[int, int] | None:
    """The pixel of a small thing without a name, found by its look in a sharp picture of its own (alice/reflex/eye.py): right round the point,
    then in what the model looked at last and in a wider part round it. None: not found."""
    from concurrent.futures import ThreadPoolExecutor

    from alice.reflex import close_up

    ask = ctx.state.get("eye")  # a live session's (alice/voice/one_model.py)
    if ask is None:
        return None

    def find(part: Any, again: bool = True) -> tuple[int, int] | None:
        shots: list[Any] = []

        def shot() -> str:
            shots.append(close_up.capture(part))
            return close_up.jpeg(shots[-1])

        try:
            found = ask(goal, shot)
            if found is not None and again and shots and _moved(shots[-1], close_up.capture(part), found[0]):
                return find(part, False)  # while it looked, the list slid on
        except Exception:  # noqa: BLE001 - no picture of this screen
            return None
        return part.point(*found) if found is not None else None

    ctx.state["eye_near"] = (x, y, time.monotonic())
    if (at := find(close_up.around(screen, x, y))) is None:
        seen, when = ctx.state.get("close_up") or (None, 0.0)
        looked = [seen] if seen is not None and time.monotonic() - when <= ANSWERS and seen.width * seen.height <= screen.width * screen.height / 6 else []
        with ThreadPoolExecutor(2) as pool:
            at = next((p for p in list(pool.map(find, [*looked, close_up.around(screen, x, y, WIDER)])) if p is not None), None)
    if at is not None:
        ctx.state["eye_near"] = (*at, time.monotonic())
    return at


def _moved(then: Any, now: Any, y: float) -> bool:
    """Is the line at this height (0-1000) of a close-up another one by now? All of it, with the words beside the button."""
    from PIL import ImageChops, ImageStat

    try:
        mid, half = round(y / 1000 * then.height), max(6, then.height // 40)
        line = (0, max(0, mid - half), then.width, min(then.height, mid + half))
        apart = ImageChops.difference(then.crop(line).convert("L"), now.crop(line).convert("L")).point(lambda v: 255 if v > 40 else 0)
        return bool(ImageStat.Stat(apart).mean[0] > 255 * 0.01)
    except Exception:  # noqa: BLE001 - they can't be compared: what was found still counts
        return False


def past_the_eye(ctx: ToolContext, points: list[tuple[int, int]], height: int) -> str:
    """What to say of a few clicks by bare points (alice/tools/hands.py) on small things that nothing tells the name of ("" = they may go).
    Said once in a while: the model went round the eye that way, and pressed the icon next door."""
    if told := _other_keys(ctx, points, height):
        return told
    if ctx.state.get("eye") is None or len(points) > FEW or time.monotonic() - ctx.state.get("eye_told", -1e9) <= EYE_FOR:
        return ""
    x, y, when = ctx.state.get("eye_near") or (0, 0, -1e9)
    near = 250 * max(1.0, height / 1080)
    looked = time.monotonic() - when <= EYE_FOR and any(abs(px - x) <= near and abs(py - y) <= near for px, py in points)
    if not looked and not any(_tiny(under(px, py, 1), height) for px, py in points):
        return ""
    ctx.state["eye_told"] = time.monotonic()
    return (f"{NOT_DONE}, nothing was clicked: the small things there can't be told apart in the whole picture. Click each with reflex, and say in goal "
            "what it is: it is found by its look. If it is a game or a canvas and not an icon, send the same call again.")


def _other_keys(ctx: ToolContext, points: list[tuple[int, int]], height: int) -> str:
    """Several clicks by bare points on small buttons with names, a keypad: which ones they are, before they are pressed. A real model
    gave six points for 206029 at once, and pressed 3, 1 and 4 among them. The same ones once more: they are meant."""
    if not 2 <= len(points) <= KEYS_MOST:
        return ""
    names = []
    for px, py in points:
        chain = under_awake(px, py)
        left, top, right, bottom = chain[0][2] if chain else (0, 0, 0, 0)
        key = bool(chain) and chain[0][1] in ("Button", "SplitButton") and 0 < right - left <= 0.1 * height and 0 < bottom - top <= 0.1 * height
        names.append(chain[0][0][:30] if key else "")
    if sum(map(bool, names)) < 2 or ctx.state.get("keys_told") == names:
        return ""
    ctx.state["keys_told"] = names
    there = ", ".join(f"'{n}'" if n else "nothing" for n in names)
    return (f"{NOT_DONE}, nothing was clicked yet: at your points are, in this order, {there}. If these are exactly the ones to press, send the same call "
            "again. If one is wrong, send all steps in one call with on: the name of each button in place of points.")


def _tiny(chain: list[Under], height: int) -> bool:
    """Is it a small control without a name? A page or a canvas is large, and there a point is as good as it gets."""
    if not chain or any(c.isalnum() for c in chain[0][0]):
        return False
    left, top, right, bottom = chain[0][2]
    return 0 < right - left <= 0.06 * height and 0 < bottom - top <= 0.06 * height


def _in_flight(ctx: ToolContext, goal: str, x: int, y: int, began: float) -> str:
    """What to say when the thing found by its look has just been pressed ("" = press it). Told once for each press: who asks again after
    that means it. Steps given in one answer follow each other at once (`began`: when this one did), and they are all meant."""
    px, py, ended, told = ctx.state.get("eye_pressed") or (0, 0, -1e9, False)
    if told or max(abs(px - x), abs(py - y)) > SAME or not EYE_GAP <= began - ended <= IN_FLIGHT or _once_more(ctx, goal):
        return ""
    ctx.state["eye_pressed"] = (px, py, ended, True)
    return (f"not run: this very thing was pressed {max(1, round(began - ended))} s ago, and it was the right one. Many icons show nothing when they are "
            "pressed. If it was meant once, go on with the next step or say that it is done. If you do want it a second time, send the call again.")


def new_request(state: dict[str, Any]) -> None:
    """The user asked for something: it may well mean the same things again. (A browser was asked for its names here, ahead of the
    click. That question and the click's own came together, and the click's was answered up to 0.5 s later, or with the page.)"""
    for key in ("eye_pressed", "eye_near", "sure_click", "keys_row", "key_told", "keys_told", "by_look"):
        state.pop(key, None)


def _by_look(ctx: ToolContext) -> dict[tuple[str, ...], list[Any]]:
    """What was pressed by its look for the request that is being done now: what it was -> [as the model said it, told of it]."""
    done: dict[tuple[str, ...], list[Any]] = ctx.state.setdefault("by_look", {})
    return done


def _once_more(ctx: ToolContext, goal: str) -> bool:
    """Is this step meant a second time? What the user asked for says it: a model writes "tekrar tıkla" of its own accord."""
    said = norm(goal)
    return bool(_AGAIN.search(norm(_request(ctx)) or said) or _ONWARD.search(said))


def _by_look_so_far(ctx: ToolContext, goal: str) -> str:
    done = _by_look(ctx)
    done.setdefault(_about(goal), ["", False])[0] = goal[:60]
    return "Pressed so far for this request, in this order: " + "; ".join(row[0] for row in done.values()) + "." if len(done) > 1 and _request(ctx) else ""


_THINGS = re.compile(r"\b(simge|ikon|dugme|buton)\w*")
_ORDER = {"once", "ilk", "sonra", "ardindan", "ve", "ile", "de", "da", "lutfen", "hadi", "simdi"}


def _all_pressed(ctx: ToolContext) -> bool:
    """Has everything been pressed that a plain request names ("önce yazıcı simgesine, sonra zil simgesine tıkla")? As many things as it
    speaks of, each with its words in it, and no other verb or number: then nobody has to ask the model, which began again."""
    said, done = norm(_request(ctx)).strip(" .!"), _by_look(ctx)
    asked = len(_THINGS.findall(said))
    if not asked or len(done) != asked or "?" in said or _AGAIN.search(said) or re.search(r"\b(kere|kez|defa)\b", said) \
            or not re.search(r"\b(simge|ikon|dugme|buton)\w* (tikla|bas)$", said):
        return False
    words = tokens(said)
    if any(re.search(r"(sene|sana|iver|ince|inca|unca|unce|up|ip)$", w) or w in ("yaz", "ac", "kapat", "bekle", "gir", "sec", "bul", "kaydir") for w in words):
        return False
    left = set(done)
    meant = set(meant_words(said))  # "kutusu" of "çöp kutusu" is a kind of thing too
    for part in [m for m in re.split(r"\b(?:simge|ikon|dugme|buton)\w*", said)][:asked]:  # the words before each of them
        name: list[str] = []
        for w in tokens(part):  # "araç çubuğunda önce" only tells where and when
            name = [] if w in _ORDER or re.search(r"(nda|nde|daki|deki|taki|teki)$", w) else [*name, w]
        one = next((about for about in left if set(name) & meant and set(name) & meant <= set(about) <= set(words)), None)
        if one is None:
            return False
        left.discard(one)
    return True


def _and_all(ctx: ToolContext, told: str) -> str:
    """A step that was made already is asked for again. If it was the whole request, the turn ends here: told to say so, a real model
    pressed on for a minute."""
    from alice.agent import ALL_DONE
    from alice.voice.one_model import _one_press

    said = norm(_request(ctx)).strip(" .!")
    code, _row, so_far = _code(ctx)
    typed_in = bool(code) and so_far == len(code) and bool(re.search(r"\b(gir|tusla|yaz)$", said)) and not _MORE.search(said)
    return f"{told} {ALL_DONE}" if told and "?" not in said and (typed_in or _all_pressed(ctx) or bool(ctx.state.get("sure_click")) and _one_press(said)) else told


def _with_its_row(ctx: ToolContext, goal: str) -> str:
    """The goal, or the request when only that tells the row: asked for the button of one row, a real model gave only what stands on it."""
    request = _request(ctx)
    asked = norm(request).strip(" .!")
    if _ROW.search(norm(goal)) or not _ROW.search(asked) or _MORE.search(asked) or not re.search(r"\b(tikla|bas)$", asked):
        return goal
    quoted = re.search(r"[\"“]([^\"“”]+)[\"”]", goal)
    name = tokens(quoted[1]) if quoted else [w for w in tokens(goal) if w not in ("tikla", "bas") and not _THINGS.match(w)]
    return request if name and set(name) <= set(tokens(asked)) else goal


def _pressed_before(ctx: ToolContext, goal: str) -> str:
    """What to say when this icon was pressed before for the same request ("" = press it). Told once for each. Of "the printer, then the
    bell" a real model pressed both, and both again, five times: an icon looks the same afterwards."""
    done = _by_look(ctx)
    row = done.get(_about(goal))
    if re.search(r"\d", goal):  # the keys of a code: one of them comes more than once, and their order is looked after by itself
        return ""
    if row is None or row[1] or not _request(ctx) or _once_more(ctx, goal) or getattr(ctx.state.get("agent"), "lasting", ""):
        return ""
    row[1] = True
    return ("not run: that one has been pressed already for this request. Pressed so far, in this order: " + "; ".join(r[0] for r in done.values())
            + ". Icons look the same afterwards. If that is all they asked for, say now that it is done. If this one is meant a second time, send the call again.")


def _about(goal: str) -> tuple[str, ...]:
    """What a goal is about, however it is said: "X satırındaki Aç düğmesine tıkla", "X satırındaki Aç'a bas"."""
    return tuple(sorted(w for w in meant_words(goal) if not _AGAIN.search(w))) or tuple(tokens(goal))


def _request(ctx: ToolContext) -> str:
    """What the user asked the live model for, if that is what is being done now ("" = not known)."""
    words, when = ctx.state.get("the_request") or ("", -1e9)
    return str(words) if time.monotonic() - when <= REQUEST_FOR else ""


def _last_line(ctx: ToolContext, goal: str) -> bool:
    """Is this line of a menu the end of a plain request, one that named the menu and what to choose in it? A real model
    had chosen it right, and then opened the menu again and chose it four times more."""
    said = norm(_request(ctx)).strip(" .!")
    if not re.search(r"\b(sec|tikla|bas|ac|kapat)$", said) or _MORE.search(said):  # in English the line's name stands anywhere
        return False
    asked, line = ([w for w in tokens(t) if w not in _LINE] for t in (_request(ctx), goal))
    return bool(asked) and asked[-1] in line and all(w in asked for w in line)


def _wrong_key(ctx: ToolContext, here: str, playing: str) -> str:
    """What to say when this key of a pad is not the next one of the code they gave ("" = press it). Said once for each key."""
    key = re.match(r"'(\d)'( |$)", here)
    code, row, so_far = _code(ctx)
    if key is None or playing or not code:
        return ""
    if so_far == len(code):
        return f"not run: all of {code} has been pressed, in the right order. Nothing of it is left: say that it is done."
    if key[1] == code[so_far] or not so_far and ctx.state.get("key_told") == (row, key[1]):  # in the middle of a code no other key is meant
        return ""
    ctx.state["key_told"] = (row, key[1])
    return (f"{NOT_DONE}, nothing was clicked: at your point is '{key[1]}'. Of {code}, {repr(code[:so_far]) if so_far else 'nothing'} is pressed so far, so the "
            f"next key is '{code[so_far]}'. Press what is left in one hands call, a click step for each key with on: its name, in this order: "
            f"{', '.join(code[so_far:])}.")


def _code(ctx: ToolContext) -> tuple[str, str, int]:
    """(the one code in their request, the keys pressed last, how many of them are its beginning). ("", ..) = there is none."""
    runs = re.findall(r"\d+", _request(ctx))
    row, when = ctx.state.get("keys_row") or ("", -1e9)
    row = row if time.monotonic() - when <= KEYS_FOR else ""
    code = runs[0] if len(runs) == 1 and len(runs[0]) >= 3 else ""
    return code, row, next(n for n in range(len(code), -1, -1) if row.endswith(code[:n]))


def wrong_keys(ctx: ToolContext, names: list[str]) -> str:
    """The same for keys pressed by hands: with the 2 of 206029 pressed, a real model sent all six once more ("" = go on)."""
    code, _row, so_far = _code(ctx)
    keys = "".join(names)
    if not code or not keys.isdigit() or len(keys) != len(names) or code[so_far:].startswith(keys):
        return ""
    if so_far == len(code):
        return f"not run: all of {code} has been pressed, in the right order. Nothing of it is left: say that it is done."
    if ctx.state.get("key_told") == (so_far, keys):
        return ""
    ctx.state["key_told"] = (so_far, keys)
    return (f"{NOT_DONE}, nothing was clicked: of {code}, {repr(code[:so_far]) if so_far else 'nothing'} is pressed so far, and it stays. "
            f"Press only what is left, in this order: {', '.join(code[so_far:])}.")


def keys_pressed(ctx: ToolContext, names: list[str]) -> None:
    """Keys pressed by hands count too. Any other button may have cleared them."""
    for name in names:
        if re.fullmatch(r"\d", name.strip()):
            _keys_so_far(ctx, name.strip())
        elif name.strip():
            ctx.state.pop("keys_row", None)


def _keys_so_far(ctx: ToolContext, key: str) -> str:
    """What to add when a key of a pad was pressed: a code shows as dots, so a real model didn't know that it was all in, and pressed on."""
    row, when = ctx.state.get("keys_row") or ("", -1e9)
    row = (row if time.monotonic() - when <= KEYS_FOR else "") + key
    ctx.state["keys_row"] = (row, time.monotonic())
    code = next((c for c in re.findall(r"\d{2,}", _request(ctx)) if row.endswith(c)), "")
    if code:
        return f"Pressed so far, in this order: {row}. That is all of {code}: nothing of it is left to press."
    return f"Pressed so far, in this order: {row}." if len(row) > 1 else ""


def _done_already(ctx: ToolContext, goal: str, began: float) -> str:
    """What to say when the step before this one was the same and did what it should ("" = do it). Told once. The Open button of a row
    was still there after it had opened it, and a real model pressed it 20 times more."""
    last, ended, told = ctx.state.get("sure_click") or ((), -1e9, False)
    if told or _about(goal) != last or not EYE_GAP <= began - ended <= IN_FLIGHT or _once_more(ctx, goal) \
            or getattr(ctx.state.get("agent"), "lasting", ""):
        return ""
    ctx.state["sure_click"] = (last, ended, True)
    return (f"not run: this very step was done {max(1, round(began - ended))} s ago: the right thing was clicked and the screen answered. It may look the "
            "same afterwards. If nothing else is left of what they asked for, say that it is done. Only if they want it twice, send the call again.")


def _unclear_again(ctx: ToolContext, screen: Any, x: int, y: int) -> ToolResult | None:
    """The same click right after one whose effect could not be told: pressed twice, a switch is where it was before."""
    from alice.reflex import close_up

    last, ctx.state["unclear_click"] = ctx.state.get("unclear_click"), None
    agent = ctx.state.get("agent")
    if last is None or getattr(agent, "lasting", "") or time.monotonic() - last[2] > AGAIN or max(abs(last[0] - x), abs(last[1] - y)) > SAME:
        return None
    shown = close_up.show_point(ctx, screen, x, y)
    return ToolResult("not run: you clicked this a moment ago and it could not be told what came of it. A second click may undo the first. "
                      + (f"{CLOSE} shows how it is there now. " if shown else "Look at the newest picture. ")
                      + "If what they asked for is so, it is done. Only if it isn't, send the call once more.")


_DOWN_WITH = frozenset({"ctrl", "control", "shift", "alt", "win", "windows", "cmd", "command", "option", "meta"})
_ERASES = re.compile(r"\b(sil(in)?|temizle\w*|bosalt\w*|delete|clear|erase|empty|remove)\b")
STILL_THERE = ("NOT CONFIRMED: the text still stands in the field, nothing of it was deleted. Click into the text itself and do it once more, or "
               "tell the user that it is still there.")
EMPTY_NOW = "the field is empty now: it was read after the keys."


def combined(keys: list[str] | None) -> list[str]:
    """["ctrl", "a"] is ctrl+a: pressed one after the other nothing is selected, and an "a" is typed."""
    out: list[str] = []
    held: list[str] = []
    for key in (str(k).strip() for k in keys or []):
        if not key:
            continue
        if key.lower() in _DOWN_WITH:
            held.append(key)
            continue
        out.append("+".join([*held, key]))
        held = []
    return [*out, *held]


def _all_chosen(press_first: list[str]) -> bool:
    return any(k.lower().replace(" ", "").replace("control", "ctrl").replace("command", "ctrl").replace("cmd", "ctrl") == "ctrl+a" for k in press_first)


def _emptied(before: list[str], most: float = 0.6) -> str:
    """After the keys that delete all of a field: what stands in it, read. "" where the program doesn't tell."""
    if not any(have.strip() for have in before):
        return ""
    end = time.monotonic() + most
    while True:
        f = typed.focus()
        now = typed.stood(f, " " * 60) if f is not None else []
        if not now:
            return ""
        if not any(have.strip() for have in now):
            return EMPTY_NOW
        if time.monotonic() >= end:
            return STILL_THERE if now == before else ""
        time.sleep(0.05)


def run(ctx: ToolContext, goal: str, at: Any = None, text: str = "", keys: list[str] | None = None,
        press_first: list[str] | None = None, hold_seconds: float | None = None, title: str = "", expect: str = "", place: str = "screen") -> ToolResult:
    """`expect`: what the model says will be seen if it works. `place`: the picture `at`
    is a point of. Click the point, then press, type and press again: whichever of them were given, in this order."""
    from alice.agent import ALL_DONE, CLICK_DONE, CLICKED
    from alice.modes import dry_run, own
    began = time.monotonic()
    goal = re.sub(r"(?<!\w)['‘]([^'‘’]{1,80})['’](?!\w)", r'"\1"', goal or "")  # "'2' tuşuna tıkla": quotes too
    from alice.modes.background import quiet
    from alice.modes.policy import current_mode, guard
    from alice.reflex.observers import user_windows

    keys, press_first = combined(keys), combined(press_first)
    if at not in (None, [], "") and _RIGHT.search(norm(goal)) and [k.lower() for k in keys] == ["right"]:
        keys = []  # the button of the mouse, not the arrow key: in a menu that arrow opens what the caret is on
    erases = _all_chosen(press_first) and not text and (
        bool(keys) and keys[-1].lower() in ("backspace", "delete", "del") or not keys and _ERASES.search(norm(goal)) is not None)
    if erases and not keys:
        keys = ["backspace"]  # "delete what is in the field", text "": all of it was chosen and nothing deleted

    if at in (None, [], "") and not text and not press_first and (sent := quiet.media_keys(ctx, "reflex", quiet.only_media(keys))) is not None:
        return sent
    guard(ctx, "hands", "hands")  # it sends through hands: Background mode allows that where ALICE has a mouse of her own
    hand = own.hand_for(ctx)
    theirs = next((w for w in user_windows() if norm(title) in norm(str(w.title))), None) if title and hand is not None else None
    if hand is not None and theirs is not None and theirs.handle and hand.on_top(int(theirs.handle)):
        hand.turn_to(int(theirs.handle))  # it is on the screen: no need to bring it before the user's window
        screens.SCREENS.brought(int(theirs.handle))
    elif title and current_mode(ctx) == "drive" and not dry_run.active(ctx):
        from alice.reflex.observers import foreground_title
        from alice.tools.desktop import focus_window

        if norm(title) not in norm(foreground_title()):
            focus_window(title)
            seen = stale.seen_by(ctx)
            if seen is not None:
                seen.front = stale.front_window()  # brought forward by this very call
    # The point is of the picture it was chosen in; without one it is about the window it goes to
    screen, monitor = hands.pictured(ctx) if at not in (None, [], "") else hands.the_screen()
    tool, planned = hands.Hands(), dry_run.active(ctx)
    said = norm(goal)
    here, digit, known, by_look, in_menu, did, notes = "", "", False, False, False, [], []
    earlier = before = None
    spot: tuple[int, int] | None = None
    if at not in (None, [], ""):
        y, x = _point(at)
        first, named, part, when = ctx.state.get("asked_about", {}).pop(tuple(tokens(goal)), None) or (None, False, None, 0.0)
        newest = (ctx.state.get("close_up") or (None,))[0]  # of a `look` since then: that is what it points into now
        if part is not None and (time.monotonic() - when > ANSWERS or newest not in (part, *(row[2] for row in ctx.state["asked_about"].values()))):
            first = part = None
        if place == "close_up" and first == (y, x):  # the very numbers of the whole picture: they aren't a place in the close-up
            if not named:
                ctx.state["asked_about"][tuple(tokens(goal))] = (None, False, part, when)
                return ToolResult(f"{NOT_DONE}, nothing was clicked: that is the same point again, and the thing is not there. Give a better one. {WHOLE}")
            place = "screen"  # "it is the right thing after all"
        if place == "close_up" and part is not None:
            px, py = part.point(y, x)
        elif place == "close_up":
            from alice.reflex import close_up

            px, py = close_up.last(ctx).point(y, x)
        else:
            px, py = screen.point(y, x)
        if _SCROLLS.search(said) and not text and not press_first and not re.search(r"\b(tikla\w*|click\w*)\b", said):
            # It gives the place to scroll at. A click there first stopped the video the user was watching
            up = bool(_UP.search(said)) or any(norm(str(k)).replace(" ", "") in ("up", "pageup") for k in keys or [])
            return tool._run(ctx, [Step("scroll", [(px, py)], amount=-SCROLL if up else SCROLL, said=1)], screen, monitor, expect=expect)
        place_of = _with_its_row(ctx, goal)
        edges, pointed_at = (screen.left, screen.top, screen.left + screen.width, screen.top + screen.height), (px, py)
        if not planned and not text and not keys and (told := _done_already(ctx, goal, began)):
            return ToolResult(_and_all(ctx, told))
        ctx.state["sure_click"] = None
        try:
            seen_names = ctx.state.get("shown_names") or ()
            if ctx.state.get("eye") is not None:  # it looks at every new point, also when it didn't find the thing at the one before
                px, py, here, known = settle_on(place_of, px, py, screen.holds, edges, [n for n in seen_names if n[0]])
            else:
                px, py, here, known = settle_on(place_of, px, py, screen.holds, edges, seen_names)
        except Ask as e:
            # Not twice for one click, and a game has no time for a second look
            playing = getattr(ctx.state.get("agent"), "lasting", "")
            if not e.args[1] and not playing and not planned and (seen := _eye(ctx, place_of, screen, px, py)) is not None:
                if told := ("" if _code(ctx)[0] and re.search(r"\d", goal) else _in_flight(ctx, goal, *seen, began)) or _pressed_before(ctx, goal):
                    return ToolResult(_and_all(ctx, told))
                try:  # the list may have moved on while it looked, and by now the browser has begun to name its things
                    px, py, here, known = settle_on(place_of, *seen, screen.holds, edges, seen_names)
                except Ask as other:
                    if other.args[1]:
                        return _ask(ctx, screen, *seen, *other.args, goal=goal, at=None)
                    px, py = seen
                pointed_at = px, py
                place, by_look = "close_up", not known
            elif e.args[1] or place != "close_up" and not playing and e.args[0] not in seen_names:  # asked once: then its point is taken
                return _ask(ctx, screen, px, py, *e.args, goal=goal, at=(y, x) if place != "close_up" else None)
        # A key without a name for Windows is the one the goal speaks of
        digit = here or (f"'{n[0]}'" if len(n := re.findall(r"\d", goal)) == 1 and small(goal) else "")
        if not planned and not text and not keys and (told := _wrong_key(ctx, digit, getattr(ctx.state.get("agent"), "lasting", ""))):
            return ToolResult(_and_all(ctx, told))
        if not here:  # the next click there gets a look of its own
            ctx.state["shown_names"] = [n for n in ctx.state.get("shown_names") or [] if n[0]]
        if not planned and (again := _unclear_again(ctx, screen, px, py)) is not None:
            return again
        bare = norm(re.sub(r"[\"“][^\"“”]*[\"”]", " ", goal))  # a setting may be called "Hover"
        if _HOVER.search(bare) and not _CLICK.search(bare) and not (text or keys or press_first):  # a click there shut the menu that hovering opens
            return tool._run(ctx, [Step("move", [(px, py)], said=1)], screen, monitor, expect=expect)
        spot, landed = (px, py), stale.Check(ctx, screen)
        if not planned:
            landed.expect([(int(pointed_at[0]), int(pointed_at[1])), spot])
        # A thing that has the name is the right one wherever it has gone; a bare point is only right on the picture it is from
        if not planned and not known and place != "close_up" and (wrong := landed.landing(px, py)):
            raise why.Failed(stale.told(wrong, 1, 1), why.WRONG_WINDOW if wrong == stale.WINDOW else why.CHANGED)
        by_eye = place != "close_up"
        in_menu = not planned and any(r[1] == "MenuItem" for r in under(px, py, 1))

        def press(seen: Any, strict: bool = True) -> ToolResult:
            return tool._run(ctx, [Step(do, [spot], seconds=hold_seconds, said=1)], screen, monitor, judge=False, looked=True,
                             look=stale.Look(landed, *spot, seen) if seen is not None else None, strict=strict)

        row_of = next((r for r in under(px, py) if r[0] and r[1] in CONTROLS), None) if known and not planned and _ROW.search(norm(place_of)) else None
        do = "double_click" if _DOUBLE.search(said) else "right_click" if _RIGHT.search(said) else "click"
        for turn in range(0 if planned else FOLLOWS + 1):
            if drives(ctx):  # what lights up under the pointer is not what the click did
                tool._run(ctx, [Step("move", [spot], said=1)], screen, monitor, judge=False)
                time.sleep(HOVER)
            if row_of is not None and turn < FOLLOWS and (at_now := _in_its_row(place_of, row_of, *spot, edges)) is not None \
                    and max(abs(at_now[0] - spot[0]), abs(at_now[1] - spot[1])) > SAME and screen.holds(*at_now):
                spot = pointed_at = at_now  # more rows came in above it since
                landed.forget()
                continue
            # Both from now: a button that lit up under the pointer would count as something that moves by itself
            earlier, before = picture(monitor), picture(monitor)
            # The last look before the press: the same button of another row has the same name and looks the same
            went = landed.went(*pointed_at, before) if by_eye and before is not None else None
            if isinstance(went, tuple) and turn < FOLLOWS and not _agree(ctx, goal, went, spot, known, screen, edges):
                time.sleep(SETTLES)
                landed.forget()
                continue
            found = _follow(ctx, goal, went, spot, pointed_at, known, screen, edges) if went is not None else None
            if found is not None:
                if turn == FOLLOWS:
                    raise why.Failed(stale.told(stale.LOOKS, 1, 1), why.CHANGED)
                spot, here, known = found
                continue
            try:
                res = press(before, turn < FOLLOWS)
                break
            except hands.Slid:  # while the press was being made ready
                continue
        else:
            if not planned:  # it slides on and on
                raise why.Failed(stale.told(stale.LOOKS, 1, 1), why.CHANGED)
            res = press(None)
        if planned or "not sent" in res.text or not res.text.startswith("done:"):
            return res  # a preview, or the user said no to this step
        landed.did([spot])
        did.append(f"{do.replace('_', ' ')} on {here or ('what you named' if by_look else 'the point')}")
        if by_look:
            ctx.state["eye_pressed"] = (*spot, time.monotonic(), False)
            if so_far := _by_look_so_far(ctx, goal):
                notes.append(so_far)
            if not (text or keys or press_first) and _all_pressed(ctx):
                notes.append(ALL_DONE)
    rest: list[Step] = [Step("key", keys=[str(k)], said=0) for k in press_first or [] if str(k).strip()]
    if text:
        rest.append(Step("type", text=str(text).replace("\r\n", "\n")))
    pressed = [k for combo in keys or [] for k in str(combo).split()]
    if pressed:
        rest.append(Step("key", keys=pressed, seconds=hold_seconds))
    changed: bool | str | None = None
    if rest:
        if spot is not None:
            typed.wait_for_field(spot)
        elif not planned:
            earlier, before = picture(monitor), picture(monitor)
        held_text = typed.stood(typed.focus(), " " * 60) if erases and hand is None and not planned else []
        res = tool._run(ctx, rest, screen, monitor, judge=False, looked=spot is not None, clicked=spot)
        if planned or not res.text.startswith("done:"):
            return res
        did += [s.describe() for s in rest]
        if text and not pressed and typed.LANDED in res.text:  # read in the field: there is nothing to wait for and to compare
            told = next(line for line in res.text.splitlines() if typed.LANDED in line)
            return ToolResult("\n".join(["done: " + ", then ".join(did), f"RESULT: {told} {hands.expected(expect)}".rstrip()]))
        notes += [line for line in res.text.splitlines()[1:] if line.strip()]
        if erases and held_text and (stands := _emptied(held_text)):
            return ToolResult("\n".join(["done: " + ", then ".join(did), f"RESULT: {stands} {hands.expected(expect) if stands == EMPTY_NOW else ''}".rstrip()]))
    quick = spot is None and hands.plays(rest)
    changed = what_changed(monitor, earlier, before, hands.REACT_KEYS if quick else REACT,
                           places(screen, [Step("click", [spot])]) if spot is not None else (), hands.REST_PLAY if quick else hands.REST,
                           hands.in_window(screen, spot) if spot is not None else None)
    line = "done: " + ", then ".join(did)
    if in_menu and not rest and changed is not False and not any(r[1] == "MenuItem" for r in under(*spot, 1)):
        # It shuts when a line is taken, and fades out: that was "can't be told", and the model began again from the first menu
        return ToolResult(f"{line}\nRESULT: chosen from the menu, and the menu has shut, as it does when a line was taken. This step is done. "
                          + (ALL_DONE if _last_line(ctx, goal) else hands.expected(expect)))
    if not rest and spot is not None and changed is not False:
        if key := re.match(r"'(\d)'( |$)", digit):
            notes += [n for n in [_keys_so_far(ctx, key[1])] if n]
        elif "(Button)" in here:
            ctx.state.pop("keys_row", None)  # it may have cleared them
    if here and not known and (wanted(goal) or here.endswith(tuple(f"({role})" for role in CONTROLS))):
        notes.append(f"What is at that point is called {here}. If that is not what they meant, the picture shows it: put it right.")
    if spot is not None and known and changed in (True, hands.SMALL) and not rest:
        ctx.state["sure_click"] = (_about(goal), time.monotonic(), False)
    if changed is None and spot is not None:
        ctx.state["unclear_click"] = (*spot, time.monotonic())
    if by_look:
        ctx.state["eye_pressed"] = (*spot, time.monotonic(), False)  # from now: the look at what came of it took its time
    if by_look and changed is not True and not rest:
        # One verdict. "Pressed, go on", "NOT CONFIRMED" and "try another point" in one result: it pressed the right icon again, and told the
        # user that it can't be clicked
        shown = _near(ctx, screen, *spot)
        notes.append(f"RESULT: pressed, and it was the right one: it was found by its look. {f'{CLOSE} shows it. ' if shown else ''}Whether anything came of it "
                     f"can't be measured, many icons show nothing. Take the next step; if this was the last one, say that you pressed it. {hands.expected(expect)}".rstrip())
    elif changed in (True, hands.SMALL) and spot is not None and known and not rest:
        notes.append(CLICK_DONE if not expect else f"{CLICKED} {hands.expected(expect)}")
    elif changed:
        shown = changed == LITTLE and spot is not None and _near(ctx, screen, *spot)
        notes.append("RESULT: sent, and the screen changed" + (f", only at that place. {CLOSE} shows it. " if shown else ". ")
                     + (hands.expected(expect) or "Does the picture show what they asked for? Only this was done; if more is left, take the next step."))
    elif changed is None:
        shown = spot is not None and not rest and small(goal) and _near(ctx, screen, *spot)
        notes.append(f"{SEE} {f'{CLOSE} shows the place, the pink ring is where you clicked. ' if shown else ''}{hands.expected(expect)}".rstrip())
    else:
        shown = spot is not None and not rest and small(goal) and _near(ctx, screen, *spot)  # a dot in a code field is too small to be measured
        notes.append(f"RESULT: {NOT_SEEN}: it was sent, and no change on the screen was measured. {f'{CLOSE} shows the place. ' if shown else ''}The picture decides: if it shows "
                     "what they asked for, it is done, and say so. If it doesn't, it did not work: try another point or another way, and don't say "
                     f"it is done. {hands.expected(expect)}".rstrip())
    return ToolResult("\n".join([line, *notes]))


def _near(ctx: ToolContext, screen: Any, x: int, y: int) -> bool:
    from alice.reflex import close_up

    return close_up.show_point(ctx, screen, x, y)
