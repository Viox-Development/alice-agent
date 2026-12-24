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
from alice.tools import hands, screens, stale, typed, why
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

_SCROLLS = re.compile(r"\b(kaydir\w*|scroll\w*)\b")
_UP = re.compile(r"\b(yukari\w*|up|page ?up)\b")

_PRESS = re.compile(r"\b(press\w*|hit|tap|spam\w*|tus\w*|ok tus\w*|bas|basar\w*|basip|basmaya|tusla\w*)\b")
_DOUBLE = re.compile(r"\b(double[- ]?click\w*|cift tikla\w*|iki kere tikla\w*)\b")
_RIGHT = re.compile(r"\b(right[- ]?click\w*|sag tikla\w*|sag tus\w*)\b")

Under = tuple[str, str, tuple[int, int, int, int]]
Edges = tuple[float, float, float, float]  # of the screen: left, top, right, bottom
# Small things that stand side by side: here the next one is easily hit. A page, a list or a picture is no such thing.
CONTROLS = frozenset({"Button", "SplitButton", "MenuItem", "TabItem", "ListItem", "CheckBox", "RadioButton", "Hyperlink", "TreeItem", "DataItem", "ComboBox"})
FIT_REACH = 80.0  # thousandths of the screen round the point
BETTER = 0.25  # so much better a neighbour's name must fit


class Ask(Exception):
    """Nothing was clicked: the thing at the point is called something else. The model gets a close-up and decides."""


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


def is_it(want: tuple[str, ...], chain: list[Under]) -> Under | None:
    """The one of these that has the name."""
    for row in chain:
        have = tokens(row[0])
        if have and all(any(same_word(w, h) for h in have) for w in want):
            return row
    return None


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


def settle_on(goal: str, x: int, y: int, on: Any, screen: Edges | None = None, seen: Any = ()) -> tuple[int, int, str, bool]:
    """(x, y, what is there, whether it is the thing named). `on(x, y)`: is this point on the screen the model saw?
    `screen`: its edges. `seen`: (what is there, what it was
    called) of the places it was shown in a close-up already."""
    from alice.reflex.observers import is_window_chrome
    from alice.tools.named import beside

    quoted = next(iter(re.findall(r"[\"“]([^\"“”]{1,120})[\"”]", goal)), "")
    want, chain = tuple(tokens(quoted)) or wanted(goal), under(x, y)
    named = next((r for r in chain if r[0] and r[1] not in ("Window", "Document", "Pane")), None)
    if named is None:
        return x, y, "", False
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
    if one is not None:
        mid = round((one.rect[0] + one.rect[2]) / 2), round((one.rect[1] + one.rect[3]) / 2)
        if on(*mid) and any(r[0] and (r[0] in one.name or one.name in r[0]) for r in under(*mid)):  # it can really be seen there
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


def _ask(ctx: ToolContext, screen: Any, x: int, y: int, pair: tuple[str, str], called: str) -> ToolResult:
    from alice.reflex import close_up

    ctx.state["shown_names"] = [*(ctx.state.get("shown_names") or [])[-5:], pair]
    shown = close_up.show_point(ctx, screen, x, y)
    return ToolResult(f"{NOT_DONE}, nothing was clicked yet: at that point is {called}, and nothing with the name you gave can be found."
                      + (f" {CLOSE} shows the place, the pink ring is your point." if shown else "")
                      + " If it is the right thing after all (its name may be in another language), send the same call again. If not, give the "
                        "right place" + (', in this picture with picture = "close_up" or in the whole one.' if shown else "."))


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


def run(ctx: ToolContext, goal: str, at: Any = None, text: str = "", keys: list[str] | None = None,
        press_first: list[str] | None = None, hold_seconds: float | None = None, title: str = "", expect: str = "", place: str = "screen") -> ToolResult:
    """`expect`: what the model says will be seen if it works. `place`: the picture `at`
    is a point of. Click the point, then press, type and press again: whichever of them were given, in this order."""
    from alice.agent import CLICK_DONE, CLICKED
    from alice.modes import dry_run, own
    from alice.modes.background import quiet
    from alice.modes.policy import current_mode, guard
    from alice.reflex.observers import user_windows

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
    # The point is of the picture it was chosen in; without one it is about the window it goes to
    screen, monitor = hands.pictured(ctx) if at not in (None, [], "") else hands.the_screen()
    tool, planned = hands.Hands(), dry_run.active(ctx)
    said = norm(goal)
    here, known, did, notes = "", False, [], []
    earlier = before = None
    spot: tuple[int, int] | None = None
    if at not in (None, [], ""):
        y, x = _point(at)
        if place == "close_up":
            from alice.reflex import close_up

            px, py = close_up.last(ctx).point(y, x)
        else:
            px, py = screen.point(y, x)
        if _SCROLLS.search(said) and not text and not press_first and not re.search(r"\b(tikla\w*|click\w*)\b", said):
            # It gives the place to scroll at. A click there first stopped the video the user was watching
            up = bool(_UP.search(said)) or any(norm(str(k)).replace(" ", "") in ("up", "pageup") for k in keys or [])
            return tool._run(ctx, [Step("scroll", [(px, py)], amount=-SCROLL if up else SCROLL, said=1)], screen, monitor, expect=expect)
        edges, pointed_at = (screen.left, screen.top, screen.left + screen.width, screen.top + screen.height), (px, py)
        try:
            px, py, here, known = settle_on(goal, px, py, screen.holds, edges, ctx.state.get("shown_names") or ())
        except Ask as e:
            return _ask(ctx, screen, px, py, *e.args)
        if not planned and (again := _unclear_again(ctx, screen, px, py)) is not None:
            return again
        spot, landed = (px, py), stale.Check(ctx, screen)
        if not planned:
            landed.expect([(int(pointed_at[0]), int(pointed_at[1])), spot])
        # A thing that has the name is the right one wherever it has gone; a bare point is only right on the picture it is from
        if not planned and not known and place != "close_up" and (wrong := landed.landing(px, py)):
            raise why.Failed(stale.told(wrong, 1, 1), why.WRONG_WINDOW if wrong == stale.WINDOW else why.CHANGED)
        by_eye = place != "close_up"

        def press(seen: Any, strict: bool = True) -> ToolResult:
            return tool._run(ctx, [Step(do, [spot], seconds=hold_seconds, said=1)], screen, monitor, judge=False, looked=True,
                             look=stale.Look(landed, *spot, seen) if seen is not None else None, strict=strict)

        do = "double_click" if _DOUBLE.search(said) else "right_click" if _RIGHT.search(said) else "click"
        for turn in range(0 if planned else FOLLOWS + 1):
            if drives(ctx):  # what lights up under the pointer is not what the click did
                tool._run(ctx, [Step("move", [spot], said=1)], screen, monitor, judge=False)
                time.sleep(HOVER)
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
        did.append(f"{do.replace('_', ' ')} on {here or 'the point'}")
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
        res = tool._run(ctx, rest, screen, monitor, judge=False, looked=spot is not None, clicked=spot)
        if planned or not res.text.startswith("done:"):
            return res
        did += [s.describe() for s in rest]
        if text and not pressed and typed.LANDED in res.text:  # read in the field: there is nothing to wait for and to compare
            return ToolResult("\n".join(["done: " + ", then ".join(did), f"RESULT: {typed.LANDED} {hands.expected(expect)}".rstrip()]))
        notes += [line for line in res.text.splitlines()[1:] if line.strip()]
    quick = spot is None and hands.plays(rest)
    changed = what_changed(monitor, earlier, before, hands.REACT_KEYS if quick else REACT,
                           places(screen, [Step("click", [spot])]) if spot is not None else (), hands.REST_PLAY if quick else hands.REST)
    line = "done: " + ", then ".join(did)
    if here and not known and (wanted(goal) or here.endswith(tuple(f"({role})" for role in CONTROLS))):
        notes.append(f"What is at that point is called {here}. If that is not what they meant, the picture shows it: put it right.")
    if changed is None and spot is not None:
        ctx.state["unclear_click"] = (*spot, time.monotonic())
    if changed is True and spot is not None and known and not rest:
        notes.append(CLICK_DONE if not expect else f"{CLICKED} {hands.expected(expect)}")
    elif changed:
        shown = changed == LITTLE and spot is not None and _near(ctx, screen, *spot)
        notes.append("RESULT: sent, and the screen changed" + (f", only at that place. {CLOSE} shows it. " if shown else ". ")
                     + (hands.expected(expect) or "Does the picture show what they asked for? Only this was done; if more is left, take the next step."))
    elif changed is None:
        notes.append(f"{SEE} {hands.expected(expect)}".rstrip())
    else:
        notes.append(f"RESULT: {NOT_SEEN}: it was sent, and no change on the screen was measured. The picture decides: if it shows "
                     "what they asked for, it is done, and say so. If it doesn't, it did not work: try another point or another way, and don't say "
                     f"it is done. {hands.expected(expect)}".rstrip())
    return ToolResult("\n".join([line, *notes]))


def _near(ctx: ToolContext, screen: Any, x: int, y: int) -> bool:
    from alice.reflex import close_up

    return close_up.show_point(ctx, screen, x, y)
