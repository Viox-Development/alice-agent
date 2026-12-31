"""ALICE's hands for a model that sees the screen: several steps in one call, at the points it sees.

`reflex` takes a goal and finds the target by its name, which is right for a button or a link. It can't do what has no
name: draw a lemon, drag eight cards one after another, turn a street view, tap a beat, play 2048. For that the model
gives the points itself, 0-1000 of the picture it has just been shown (y first, like `look` and the screen agent), and
all steps it is already sure of go out in one call, without another answer of the model between them.

What holds for every other input holds for each step here: the mode, "ask before each step", the safety gate, Stop,
double Esc, the user's own hand and voice (alice/modes/drive.py). A step that is refused ends the call, and the answer
says how many were done.
"""

from __future__ import annotations

import re
import sys
import time
from contextlib import ExitStack, nullcontext, suppress
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Iterator

from alice.reflex.close_up import Region
from alice.tools import held, mouse, screens, stale, typed, until, why
from alice.tools import pace as pacing
from alice.tools.computer import AGAIN
from alice.tools.base import COMPUTER, Tool, ToolContext, ToolError, ToolResult, obj
from alice.tools.carried import Carry
from alice.tools.pace import Pace

MAX_STEPS = 60
MAX_TIMES = 100
MAX_SECONDS = 60.0  # s of one call, waits included: after that the model looks again
FRAME = 0.012  # s between two moves of a line
DRAG = 0.35  # s for a drag that names no time
GRIP = 0.05  # s the button is down before a drag moves, and before it lets go: drag and drop needs to notice both
SHORT = 0.1  # s: a click held no longer than this is a click, given time for an app that looks at the real mouse on a clock
FIRST_GRIP = 0.25  # s before it lets go of the first thing it moves in a call: a browser begins its first drag late, and a button
# that was up again by then dropped the thing with the next one, in another place
GAP = 0.03  # s between two inputs of a step that names no time
CHUNK = 40  # characters typed at a time: between two the user can stop her
PACE = 0.003  # s after each of them (Windows)
SETTLE = 0.6  # s at most for the screen to come to rest after the last step
WATCH_EVERY = 0.07  # s between two pictures while watching
WATCH_MAX = 9  # pictures on one sheet
DRIFT = 8.0  # px the pointer may be away from where she put it before it counts as the user's hand
REACH = 110  # px each way round a followed thing in which it is looked for in the next picture
WATCHED = "changes while watching"  # in the result of a call that has pictures of what it watched
ROUGHLY = 80  # 0-255: the same for the colour as the model names it
ALIKE = 48  # 0-255: a pixel whose channels are all this close to the followed colour belongs to it
A_CLICK = 1.0  # s: Gemini fills in "seconds": 1 for every click. Holding a button that long is another thing than clicking it
REACT = 0.8  # s at most for the first sign that clicks or drags did something...
REACT_KEYS = 0.35  # s ...and that keys did: in a game many of them rightly change nothing, and the next ones wait
CALM = 0.6  # s at most after that for the screen to come to rest
REST = 0.3  # s without a change that are rest: a button lights up first, and what it opens comes a moment later...
REST_PLAY = 0.1  # s ...but a game or a list answers an arrow at once: a move there took as long as two
AGAINS = 2  # times a press is made ready once more because the thing slid away just then
SHOWN = 0.25  # s an app gets to show which thing was pressed, when that isn't sure
CLOSES_UP = 0.15  # s for the rest of a list to close up after she took something out of it
SHOWS = 0.25  # s for a menu to open under the pointer
HOVER = 0.08  # s for a thing to show that the pointer is on it, before the picture its click is judged by
CHANGED = "RESULT: the screen changed."
ASKED_FOR = "The picture shows whether it is what they asked for."
SEE = ("RESULT: UNCLEAR: sent. Something on the screen moves by itself, so this can't be measured and only your eyes can tell. If the "
       "picture shows what they asked for, it is done, and say so; if it doesn't, it isn't. Look before you do it again.")
NOT_SEEN = "NOT CONFIRMED"  # in the result of an input that left no mark on the screen (alice/voice/deeds.py)

CLICKS = {"click": ("left", 1), "double_click": ("left", 2), "triple_click": ("left", 3), "right_click": ("right", 1)}
BUTTONS = ("left", "right", "middle", *mouse.SIDE)
POINTED = (*CLICKS, "move", "drag", "scroll", "follow")
DOES = (*POINTED, "press", "release", "key", "type", "wait", "watch")
NAMED = 1.5  # s to look for the name of a thing whose point is known as well
SEES = 6.0  # s for what a step was expected to bring
FAR = 3000  # thousandths of the picture: the most one step moves the mouse by


@dataclass
class Step:
    do: str
    points: list[tuple[int, int]] = field(default_factory=list)  # pixels on the screen
    keys: list[str] = field(default_factory=list)
    text: str = ""
    seconds: float | None = None
    amount: int = 5
    button: str = "left"
    times: int = 1
    every: float = 0.0
    colour: tuple[int, int, int] | None = None  # of the thing to follow
    said: int = 0  # points as the model gave them, before a curve was laid through
    grip: float = GRIP  # s it holds on at the end of a drag
    hold: list[str] = field(default_factory=list)  # keys and buttons that stay down meanwhile (alice/tools/held.py)
    until: str = ""  # wait: what for (alice/tools/until.py)
    by: tuple[int, int] | None = None  # move: so many pixels right and down from where the pointer is
    here: bool = False  # click where the pointer is, and don't move it
    sideways: bool = False  # scroll
    press: float = GRIP  # s the button is down before it moves
    corners: Pace | None = None  # go from point to point, nothing between them, and stay on each as long as this says
    carry: Carry | None = None  # it moves a thing from one place to another: was it picked up? (alice/tools/carried.py)
    number: int = 0  # which step of the call
    on: str = ""  # what its target is called, looked for right before the step (alice/tools/by_name.py)
    to: str = ""  # drag: ...and what it is dropped on
    see: str = ""  # what has to be there after it, by its name; the steps after it are meant for that

    def describe(self) -> str:
        what = self.do.replace("_", " ")
        if self.keys:
            what += " " + " ".join(self.keys[:8]) + (" ..." if len(self.keys) > 8 else "")
        if self.until:
            what += f" until {self.until}"
        elif self.text:
            what += f" {len(self.text)} characters"
        if self.by is not None:
            what += f" by {self.by[0]} right, {self.by[1]} down"
        if self.sideways:
            what += " sideways"
        if self.on:
            what += f' "{self.on[:40]}"' + (f' to "{self.to[:40]}"' if self.to else "")
        elif len(self.points) > 1:
            what += f" through {self.said} points" if self.do in ("drag", "move") else f" on {len(self.points)} points"
        return what + (f" x{self.times}" if self.times > 1 else "") + (f" holding {'+'.join(self.hold)}" if self.hold else "")

    def strokes(self) -> list[Step]:
        """The step as single inputs: each click and each key of it is checked and sent for itself."""
        if self.do in CLICKS:
            once = [replace(self, points=[p]) for p in self.points]
        elif self.do == "key":
            once = [replace(self, keys=[k]) for k in self.keys]
        else:
            once = [self]
        return once * self.times


def _number(value: Any, name: str, low: float, high: float) -> float:
    from alice.tools.computer import as_number

    return min(high, max(low, as_number(value, name)))


def read_plan(raw: list[Any], screen: Region) -> list[Step]:
    """All steps, read before the first is sent. What a `press` leaves down is held by those after it, up to its `release`."""
    pressed: list[str] = []
    plan = []
    for n, one in enumerate(raw, 1):
        plan.append(read_step(one, n, screen, pressed))
    return plan


_KIND = re.compile(r"\s+(d[üu][ğg]mesi(ni|ne)?|butonu(nu|na)?|tu[şs]u(nu|na)?|button|key)$", re.I)


def _bare(name: str) -> str:
    """The name alone. A real model gave '"2" düğmesi' for the key 2: nothing is called that, so its point was taken, and that was the 3."""
    quoted = re.search(r"[\"“]([^\"“”]+)[\"”]", name)
    return (quoted[1] if quoted else _KIND.sub("", name)).strip() or name


def read_step(raw: Any, n: int, screen: Region, pressed: list[str] | None = None) -> Step:
    """One step as the model wrote it. ToolError says which one is wrong, before any of them is sent. `pressed`: what earlier
    steps have left down; a press or a release changes it."""
    if not isinstance(raw, dict):
        raise ToolError(f"step {n} must be an object with `do`")
    do = str(raw.get("do") or "").strip().lower()
    if do == "press" and raw.get("hold") and raw.get("keys"):  # ctrl held for this step and a: a combination. As a press it left a down
        raw, do = {**raw, "do": "key"}, "key"
    if do not in DOES:
        raise ToolError(f"step {n}: do is one of {', '.join(DOES)}, not '{do}'")
    step = Step(do)
    points = pairs(raw.get("points") or [], do)
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise ToolError(f"step {n}: a point is [y, x], each 0-1000 of the picture")
        y, x = (_number(v, "point", -1e9, 1e9) for v in p)
        if not (0 <= y <= 1000 and 0 <= x <= 1000):
            raise ToolError(f"step {n}: [{y:g}, {x:g}] is outside the picture; a point is [y, x], each 0-1000 of it")
        step.points.append(_inside(screen, *screen.point(y, x)))
    if do == "move" and raw.get("by") is not None and not step.points:
        by = raw["by"]
        if not isinstance(by, (list, tuple)) or len(by) != 2:
            raise ToolError(f"step {n}: by is [down, right], each in thousandths of the picture; a minus is up or left")
        down, right = (_number(v, "by", -FAR, FAR) for v in by)
        step.by = round(right / 1000 * screen.width), round(down / 1000 * screen.height)
    step.here = raw.get("here") is True and do in (*CLICKS, "scroll") and not step.points
    step.sideways = raw.get("sideways") is True and do == "scroll"
    step.on, step.to, step.see = (" ".join(str(raw.get(k) or "").split())[:200] for k in ("on", "to", "see"))
    step.on, step.to = _bare(step.on), _bare(step.to)
    if step.on and do not in (*POINTED, "type") or step.to and do != "drag":
        raise ToolError(f"step {n}: {'to is for drag' if step.to else 'on is for ' + ', '.join((*POINTED, 'type'))}")
    if do in POINTED and not step.points and step.by is None and not step.here and not step.on:
        raise ToolError(f"step {n}: {do} needs points, or on: the name of the thing")
    step.said = len(step.points)
    if raw.get("curve") is True and do in ("drag", "move"):
        step.points = [_inside(screen, *p) for p in rounded(step.points)]
    if do == "drag" and len(step.points) + bool(step.on) + bool(step.to) < 2:
        raise ToolError(f"step {n}: drag needs two points or more: where it is picked up, the way, where it is let go")
    if do == "key":
        step.keys = str(raw.get("keys") or "").split()
        if not step.keys:
            raise ToolError(f"step {n}: key needs keys, e.g. 'right' or 'ctrl+s' or 'up up left'")
    _held(step, raw, n, pressed if pressed is not None else [])
    if do == "wait" and raw.get("until"):
        _until(step, raw, n)
    if do == "type":
        step.text = str(raw.get("text") or "").replace("\r\n", "\n")
        if not step.text:
            raise ToolError(f"step {n}: type needs text")
    if raw.get("seconds") is not None:
        from alice.tools.computer import as_number

        if do in (*CLICKS, "key") and as_number(raw["seconds"], "seconds") > MAX_SECONDS:  # let go early, a game or a bar is not where the model thinks
            raise ToolError(f"step {n}: a key or button can be held for {MAX_SECONDS:g} s at most, not {raw['seconds']}. Nothing was sent")
        step.seconds = _number(raw["seconds"], "seconds", 0.0, until.MOST if step.until else MAX_SECONDS)
        if do in CLICKS and step.seconds <= A_CLICK:
            step.seconds = None
    if raw.get("amount") is not None:
        step.amount = int(_number(raw["amount"], "amount", -100, 100))
    button = str(raw.get("button") or "left").lower()
    if button not in BUTTONS:
        raise ToolError(f"step {n}: button is one of {', '.join(BUTTONS)}")
    step.button = button
    if raw.get("colour"):
        rgb = re.fullmatch(r"#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})", str(raw["colour"]).strip().lower())
        if rgb is None:
            raise ToolError(f"step {n}: colour is written #rrggbb, e.g. #e02020")
        step.colour = (int(rgb[1], 16), int(rgb[2], 16), int(rgb[3], 16))
    step.times = int(_number(raw.get("times") or 1, "times", 1, MAX_TIMES))
    step.every = _number(raw.get("every") or 0, "every", 0.0, 10.0)
    if step.times * max(1, len(step.points) if do in CLICKS else len(step.keys)) > MAX_TIMES:
        raise ToolError(f"step {n}: at most {MAX_TIMES} clicks or keys in one step")
    return step


def _held(step: Step, raw: dict[str, Any], n: int, pressed: list[str]) -> None:
    from alice.tools.computer import KEY_NAMES, split_keys

    if step.do in ("press", "release"):
        names = held.read(raw.get("keys") or (f"{raw['button']}_button" if raw.get("button") else None), n)
        if step.do == "press" and not names:
            raise ToolError(f"step {n}: press needs keys: what goes down, e.g. 'left_button' or 'shift'")
        if missing := [k for k in names if (k in pressed) == (step.do == "press")]:
            raise ToolError(f"step {n}: {', '.join(missing)} is {'down already' if step.do == 'press' else 'not down'}")
        pressed[:] = [*pressed, *names] if step.do == "press" else [k for k in pressed if names and k not in names]
        step.hold = list(pressed)
        return
    step.hold = list(dict.fromkeys([*pressed, *held.read(raw.get("hold"), n)]))
    if not step.hold:
        return
    if step.do == "type":
        raise ToolError(f"step {n}: type goes without hold, and with nothing pressed; for a combination use key, e.g. 'ctrl+a'")
    own = str(raw.get("button") or CLICKS.get(step.do, ("left",))[0]).lower()
    if step.do in ("drag", *CLICKS) and own in [held.button(k) for k in step.hold]:
        raise ToolError(f"step {n}: {step.do} presses the {own} button itself, and it is down already")
    # "shift+w" while shift is held is w: pressed again it would come up in the middle
    left = [[k for k in split_keys(combo, KEY_NAMES) if k not in step.hold] for combo in step.keys]
    if not all(left):
        raise ToolError(f"step {n}: a key that is held can't be pressed as well")
    step.keys = ["+".join("+" if k == "+" else k for k in names) for names in left]


def _until(step: Step, raw: dict[str, Any], n: int) -> None:
    step.until = str(raw["until"]).strip().lower()
    if step.until not in until.KINDS:
        raise ToolError(f"step {n}: until is one of {', '.join(until.KINDS)}; the name of what you wait for goes in text")
    step.text = " ".join(str(raw.get("text") or "").split())
    if step.until in (until.THERE, until.GONE) and not step.text:
        raise ToolError(f"step {n}: wait until {step.until} needs text: the name of the window or thing, as it is written there")


def pairs(points: Any, do: str) -> list[Any]:
    """The points as a list of [y, x]. gemini-live-1 also writes them without the inner lists, [350, 420, 400, 550], and
    three calls in a row were refused for that. For a click four numbers are a box, as vision models give the place of a
    thing: its middle is meant. Whatever is no list of pairs stays as it is and is refused by the caller."""
    if not isinstance(points, (list, tuple)) or not points or isinstance(points[0], (list, tuple)):
        return list(points) if isinstance(points, (list, tuple)) else [points]
    flat = list(points)
    if len(flat) % 2:
        return [flat]
    if do in CLICKS and len(flat) == 4 and all(isinstance(v, (int, float)) for v in flat):
        top, left, bottom, right = flat
        if 0 <= bottom - top <= 200 and 0 <= right - left <= 400:
            return [[(top + bottom) / 2, (left + right) / 2]]
    return [flat[i:i + 2] for i in range(0, len(flat), 2)]


def _inside(screen: Region, x: int, y: int) -> tuple[int, int]:
    """Never the outermost pixels: the corners are pyautogui's emergency stop."""
    return (min(max(x, screen.left + 2), screen.left + screen.width - 3),
            min(max(y, screen.top + 2), screen.top + screen.height - 3))


def the_screen() -> tuple[Region, int]:
    """The monitor the model is shown (alice/voice/live.py screen_frame), and its number."""
    from alice.computer_agent import Screen
    from alice.tools.computer import _dpi_aware
    from alice.tools.imaging import screen_capture

    _dpi_aware()
    with screen_capture() as sct:
        mon = Screen._monitor(sct)
        number = next((n for n, m in enumerate(sct.monitors) if n and m == mon), 1)
    return Region(mon["left"], mon["top"], mon["width"], mon["height"]), number


def pictured(ctx: ToolContext) -> tuple[Region, int]:
    """The monitor of the picture that the running answer was made from, where that is known: with two of them she may have gone to
    the other one since."""
    seen = stale.seen_by(ctx) if screens.several() else None
    base = seen.base() if seen is not None else None
    if base is not None:
        there = screens.monitors()
        if (mon := screens.SCREENS.of(base[1], there)) is not None:
            return Region(mon["left"], mon["top"], mon["width"], mon["height"]), there.index(mon)
    return the_screen()


# ------------------------------------------------------------------ what a point or the keyboard would touch
def _elsewhere(what: str, *args: Any) -> tuple[str, str]:
    """The same from macOS's or Linux's accessibility. Without it (no permission, no AT-SPI) nothing is known, and the
    gate asks for nothing, as over a canvas."""
    try:
        if sys.platform == "darwin":
            from alice.tools import macax as reader
        else:
            from alice.tools import atspi as reader  # type: ignore[no-redef]
        return getattr(reader, what)(*args)
    except Exception:  # noqa: BLE001 - nothing readable there
        return "", ""


def under(x: int, y: int) -> tuple[str, str]:
    """(name, role) of what is at the point, for the safety gate. ("", "") where the app or the system doesn't say:
    a canvas, a game, a timeline."""
    if sys.platform != "win32":
        return _elsewhere("at_point", x, y)
    try:
        from alice import uia

        uia.ready()
        from pywinauto import Desktop

        el = Desktop(backend="uia").from_point(x, y).element_info
        for _ in range(3):  # an icon or a text inside a button has the button above it
            name = str(el.name or "").strip()
            if name or el.parent is None:
                return name[:120], str(el.control_type or "")
            el = el.parent
    except Exception:  # noqa: BLE001 - nothing readable there
        pass
    return "", ""


def typing_into(hand: Any = None) -> tuple[str, str]:
    """(name, role) of the field that has the keyboard; the role is "password" for one that hides its text. hand: ALICE's own,
    whose keyboard may be in another window than the user's."""
    if hand is not None and hand.types_elsewhere():
        return hand.field()
    if sys.platform != "win32":
        return _elsewhere("keyboard_field")
    try:
        from alice import uia

        uia.ready()
        from pywinauto.uia_defines import IUIA

        el = IUIA().iuia.GetFocusedElement()
        return str(el.CurrentName or "")[:120], "password" if el.CurrentIsPassword else ""
    except Exception:  # noqa: BLE001
        return "", ""


def typing_field(call: Call) -> typed.Focus | None:
    """What has the keyboard she types with. Of a window behind the user's, Windows tells only of the field she clicked."""
    if call.hand is None or not call.hand.types_elsewhere():
        return typed.focus()
    at = call.clicked or call.hand.at
    found = typed.at_point(at) if at is not None else None
    return found if found is not None and found.field else None


def needs_the_real_mouse(plan: list[Step]) -> str:
    """Why these steps can't be done with a mouse and a keyboard of ALICE's own on Windows, "" if they may."""
    for s in plan:
        if s.by is not None or s.here:
            return "a program that has caught the pointer hears only the user's own mouse"
        if s.button in mouse.SIDE:
            return "the buttons at the side are the user's own mouse's"
        if any(k not in ("shift", "ctrl", "alt") for k in s.hold):
            return "a key or button that stays down through other steps has to be a real one"
    return ""


def check_key(ctx: ToolContext, keys: str) -> Any:
    """The safety gate's word on a key. Enter may send what is written, so it is told which field and which window have the keyboard."""
    from alice.safety.gate import SafetyGate

    if "enter" not in keys.lower() and "return" not in keys.lower():
        return SafetyGate().check("key", keys=keys)
    from alice.modes import own
    from alice.reflex.observers import foreground_title

    hand = own.hand_for(ctx)
    name, role = typing_into() if hand is None else typing_into(hand)
    return SafetyGate().check("key", keys=keys, label=name, role=role, context=foreground_title() if hand is None else "")


def _front_elsewhere() -> str:
    """The title of the window in front on macOS and Linux X11; "" on Wayland, which tells nobody."""
    if sys.platform == "darwin":
        from alice.modes.own.mac import MacOS

        return str(getattr(MacOS().active(), "title", "") or "")
    if sys.platform.startswith("linux"):
        from alice.modes.own.x11_api import X11, session

        if session():
            api = X11()
            try:
                return str(api.title(api.active()) or "")
            finally:
                api.close()
    return ""


def place_of(ctx: ToolContext, at: Any = None) -> str:
    """The title of the window an input goes to: the one at the point, else the one with the keyboard she types with. "" where
    the system doesn't say."""
    from alice.modes import drive, own
    from alice.reflex.observers import foreground_title

    try:
        if at is not None:
            found = drive._window_at((at[0], at[1]))
            return found[1] if found is not None else foreground_title() or _front_elsewhere()
        hand = own.hand_for(ctx)
        if hand is None or not hand.types_elsewhere():
            return foreground_title() or _front_elsewhere()
        number = hand.keyboard_window()
        title = getattr(hand.api, "title", None)
        return str(title(number) if title is not None else getattr(hand.api.window(number), "title", "") or "")
    except Exception:  # noqa: BLE001 - only says where
        return ""


def _gate(ctx: ToolContext, step: Step) -> None:
    """Sending, paying, deleting, a password field: the user's yes first, as for every other click and key."""
    from alice.safety import asked
    from alice.safety.gate import SafetyGate

    if step.do == "key":
        keys = "+".join([*(k for k in step.hold if not held.button(k)), step.keys[0]])
        verdict = check_key(ctx, keys)
    elif step.do in CLICKS or step.do == "drag":
        name, role = under(*step.points[-1])  # of a drag, what it is dropped on
        verdict = SafetyGate().check(step.do, label=name, role=role)
    elif step.do == "type":
        from alice.modes import own

        hand = own.hand_for(ctx)
        name, role = typing_into() if hand is None else typing_into(hand)
        if role == "password":  # before the question: it may stay open until the call is given up and logged
            ctx.state[why.SECRET] = True
        verdict = SafetyGate().check("type", label=name, role=role)
        if verdict.allowed and step.text.endswith("\n"):  # the line break at the end is Enter, and that may send it
            verdict = check_key(ctx, "enter")
    else:
        return
    from alice.modes import own
    from alice.reflex.observers import foreground_title

    asked.must_pass(ctx, verdict, "" if own.hand_for(ctx) is not None else foreground_title(),
                    place_of(ctx, step.points[-1] if step.points and step.do not in ("key", "type") else None) if verdict.needs_confirmation else "")


def _off_limits(ctx: ToolContext, step: Step, hand: Any = None) -> None:
    """What the user keeps from her, and the administrator's windows, which take no input from her: said, not sent into
    nothing."""
    from alice.safety import readiness

    kept_away(ctx, step, hand)
    if sys.platform == "win32" and hand is None and not readiness._win_is_admin():  # her own hand is told by the window itself
        title, elevated = readiness._win_foreground_elevated()
        if elevated:
            raise ToolError(f"'{title}' runs as administrator, and Windows lets no input of ALICE's reach it, whichever "
                            "tool or key you try. Tell the user so, once, and don't try again while it is in front.")


def kept_away(ctx: ToolContext, step: Step, hand: Any = None) -> None:
    """An app the user keeps from her ([safety] never_capture_apps, private_target_only) is black in the picture, and is
    not touched either."""
    from alice.safety import privacy

    pol = privacy.policy_from(ctx.config) if getattr(ctx, "config", None) is not None else privacy.current_policy()
    if pol.active:
        front = privacy.foreground_window()
        windows = privacy.visible_windows() if step.points else None
        found: list[privacy.WindowInfo] = [front] if front is not None and not step.points else []
        if hand is not None and not step.points and hand.types_elsewhere():
            found = [w for w in privacy.visible_windows() or [] if w.handle == hand.keyboard_window()]
        for x, y in ((step.points[0], step.points[-1]) if step.points else ()):
            if windows is None:  # no list here: only the one in front is known
                found += [front] if front is not None else []
                continue
            found += [w for w in windows if w.rect and w.rect[0] <= x < w.rect[2] and w.rect[1] <= y < w.rect[3]][:1]
        if (whose := getattr(hand, "whose", None)) is not None:  # X11: the server says which window is on top there, whose place no list tells
            found = whose([step.points[0], step.points[-1]] if step.points else [])
        for w in found:
            app = privacy.excluded_app(w, pol, front.title if front is not None else "")
            if app:
                raise ToolError(f"'{app}' is there, an app the user keeps from ALICE: nothing was sent. Ask the user to do "
                                "this step themselves.")


def _not_her_own(step: Step, hand: Any = None) -> None:
    """A click on ALICE's own window would press her buttons, and the keyboard may still be hers from when the user spoke.
    (Her bar is taken out of the way instead, drive.clear_of_bar: the pictures leave it out, so nobody can point beside it.)"""
    from alice.modes import drive

    if step.do in ("key", "type"):
        if hand is not None:
            if not hand.keyboard_window():
                raise ToolError("no window of the user's can have the keyboard; click where to type first")
        elif drive._alices_window() is True:
            from alice.reflex import observers
            from alice.tools.desktop import focus_window

            behind = next(iter(observers.user_windows()), None)
            if behind is None:
                raise ToolError("ALICE's own window has the keyboard and there is no other one; click where to type first")
            focus_window(str(behind.title))
    elif step.do in POINTED and step.points:
        if drive._alices_window(step.points[0]) is True and not _the_bar(step.points[0]):
            raise ToolError("ALICE's own window is at that point, not the user's app. Point beside it, or use the keyboard")


def _the_bar(at: tuple[int, int]) -> bool:
    from alice.modes import drive
    from alice.reflex.observers import BAR_TITLE

    found = drive._window_at(at)
    return found is not None and found[1].strip() == BAR_TITLE


# ------------------------------------------------------------------ did it do anything?
def expected(expect: str) -> str:
    """What the model said would be seen if the step worked, given back to it with the picture: it judges by that, and not by
    "something changed". A step that opened the wrong thing changes the screen too."""
    expect = " ".join(str(expect or "").split())[:200]
    if not expect:
        return ""
    return (f'You expected: "{expect}". Look for that in the picture. If it is there, the step is done, whatever else is said here. If it '
            "isn't, it is not done: say so, or put it right.")


def unclear(result: str) -> bool:
    """Must somebody look before anything else is done? It had no effect that was seen, or that could be told."""
    return "RESULT: UNCLEAR" in (result or "") or NOT_SEEN in (result or "")


def not_done(result: str) -> bool:
    """Was nothing sent at all? What was to follow was planned for after it: of six digits the last four were pressed."""
    return (result or "").startswith("NOT DONE")


def picture(monitor: int) -> Any:
    from alice.tools import computer

    return computer._screen_signature(monitor)


CELL = 120  # px: one part of the screen in which a share of the pixels must change. A fixed number of parts made them three times
# as large on a 3440x1440 screen, and a pencil stroke was "nothing changed" there: ALICE drew it and said that she had not
HERE = 30  # px round the place an input went to: the smallest change there counts
SPECKS = 10  # changed pixels that are no noise


def parts(size: tuple[int, int]) -> tuple[int, int]:
    from alice.reflex.perceive import DIFF_GRID

    return max(DIFF_GRID[0], round(size[0] / CELL)), max(DIFF_GRID[1], round(size[1] / CELL))


def differences(before: Any, now: Any, moving: Any = ()) -> list[Any]:
    """The places that changed, without those that move by themselves. Fine enough for the ring round a colour in Paint:
    the share of the whole screen that `image_changed` asks for is a hundred times that."""
    from alice.reflex.perceive import changed_regions, touches

    return [r for r in changed_regions(before, now, parts(now.size)) or [] if not touches(r, moving)]


def places(screen: Region, plan: list[Step]) -> list[tuple[float, float, float, float]]:
    """Where these inputs go, as shares of the screen: round each point, along each line."""
    out = []
    for s in plan:
        if s.do not in ("click", "double_click", "right_click", "drag"):
            continue
        for a, b in zip(s.points, s.points[1:] if s.do == "drag" and len(s.points) > 1 else s.points):
            x0, x1, y0, y1 = min(a[0], b[0]) - HERE, max(a[0], b[0]) + HERE, min(a[1], b[1]) - HERE, max(a[1], b[1]) + HERE
            out.append(((x0 - screen.left) / screen.width, (y0 - screen.top) / screen.height,
                        (x1 - screen.left) / screen.width, (y1 - screen.top) / screen.height))
    return out


def shows_at(screen: Region, monitor: int, before: Any, at: tuple[int, int]) -> bool:
    """Is there anything new round this point since the picture `before`? Also when no picture can tell it."""
    now = picture(monitor)
    return now is None or now.size != before.size or touched(before, now, places(screen, [Step("click", [at])]))


def touched(before: Any, now: Any, where: Any) -> bool:
    """Did anything change right where the inputs went, be it a hairline?"""
    from PIL import ImageChops

    from alice.reflex.perceive import DIFF_PIXEL

    for left, top, right, bottom in where:
        box = (max(0, int(left * now.width)), max(0, int(top * now.height)),
               min(now.width, round(right * now.width)), min(now.height, round(bottom * now.height)))
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        diff = ImageChops.difference(before.crop(box).convert("L"), now.crop(box).convert("L"))
        if sum(diff.histogram()[DIFF_PIXEL + 1:]) >= SPECKS:
            return True
    return False


LITTLE = "little"  # a change only at the very place
SMALL = "small"  # a change too small for `differences`, elsewhere in the window the input went to: the dot of a code
CARET = 4  # px: a change that narrow is the cursor of a field, which blinks


def in_window(screen: Region, at: tuple[int, int]) -> tuple[float, float, float, float] | None:
    """The window at this point, as shares of the screen."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        u32, r = ctypes.windll.user32, wintypes.RECT()
        u32.WindowFromPoint.restype = u32.GetAncestor.restype = wintypes.HWND
        root = u32.GetAncestor(wintypes.HWND(u32.WindowFromPoint(wintypes.POINT(int(at[0]), int(at[1])))), 2)
        if not root or not u32.GetWindowRect(wintypes.HWND(root), ctypes.byref(r)):
            return None
    except Exception:  # noqa: BLE001 - no window there any more
        return None
    left, top, right, bottom = ((r.left - screen.left) / screen.width, (r.top - screen.top) / screen.height,
                                (r.right - screen.left) / screen.width, (r.bottom - screen.top) / screen.height)
    return max(0.0, left), max(0.0, top), min(1.0, right), min(1.0, bottom)


def specks(before: Any, now: Any, window: tuple[float, float, float, float]) -> bool:
    """Did a few pixels change in this window? Not the cursor of a field."""
    from PIL import ImageChops

    from alice.reflex.perceive import DIFF_PIXEL

    box = (int(window[0] * now.width), int(window[1] * now.height), round(window[2] * now.width), round(window[3] * now.height))
    if box[2] <= box[0] or box[3] <= box[1]:
        return False
    diff = ImageChops.difference(before.crop(box).convert("L"), now.crop(box).convert("L")).point(lambda v: 255 if v > DIFF_PIXEL else 0)
    at = diff.getbbox()
    return at is not None and at[2] - at[0] >= CARET and diff.histogram()[255] >= SPECKS


def plays(steps: list[Step]) -> bool:
    """Only arrows, single letters, digits and space: what they do shows at once or not at all. Enter, Tab, F5 and
    shortcuts may open something that takes a moment."""
    return bool(steps) and all(s.do == "key" and s.keys and all(len(k) == 1 or k.lower() in _AT_ONCE for k in s.keys) for s in steps)


_AT_ONCE = {"up", "down", "left", "right", "space"}


def where_the_user_works() -> list[tuple[float, float, float, float]]:
    """While ALICE works in another window with a mouse of her own, what changes in the user's is their doing, not hers."""
    from alice.modes import own

    if (rect := own.users_window()) is None:
        return []
    screen, _monitor = the_screen()
    left, top, right, bottom = rect
    return [((left - screen.left) / screen.width, (top - screen.top) / screen.height,
             (right - screen.left) / screen.width, (bottom - screen.top) / screen.height)]


def what_changed(monitor: int, earlier: Any, before: Any, most: float = REACT, where: Any = (), rest: float = REST,
                 window: tuple[float, float, float, float] | None = None) -> bool | str | None:
    """`_what_changed`, and ALICE's own hand hears of it: an app that shows nothing gets her next input another way."""
    from alice.modes import own

    changed = _what_changed(monitor, earlier, before, most, where, rest)
    if changed is False and window is not None and before is not None and earlier is not None and earlier.size == before.size:
        now = picture(monitor)
        if now is not None and now.size == before.size and not specks(earlier, before, window) and specks(before, now, window):
            changed = SMALL
    if changed is not True and screens.elsewhere(monitor):  # what it opened came up on the other monitor
        changed = True
    own.verdict(None if changed is None else bool(changed))
    return changed


def _what_changed(monitor: int, earlier: Any, before: Any, most: float = REACT, where: Any = (), rest: float = REST) -> bool | str | None:
    """Wait until the screen shows that the input did something, then until it is at rest. True or LITTLE: it did. None: it
    can't be told. `earlier` and `before` are both from before the input: what differs between them, a video, moves by
    itself. `where`: the places the input went to (`places`). `rest`: how long nothing changes when it is at rest."""
    from alice.reflex.perceive import moving_places, touches
    from alice.safety.killswitch import abortable_sleep
    from alice.tools import computer

    if before is None:
        return None
    twice = earlier is not None and earlier.size == before.size
    moving = moving_places(earlier, before, parts(before.size)) if twice else []
    users = where_the_user_works()
    still = [w for w in where if not (twice and touched(earlier, before, [w]))]  # nothing moved there by itself
    end = time.monotonic() + most
    while True:
        now = picture(monitor)
        if now is None:
            return None
        if now.size != before.size:
            computer.settle_screen(monitor, max_wait=CALM)
            return True
        here = touched(before, now, still)
        if seen := differences(before, now, [*moving, *users]):
            waited, _any = computer.settle_screen(monitor, max_wait=CALM, **({} if rest == REST else {"react": rest}))
            if here or waited < 0.9 * CALM:
                return True
            # It never came to rest: a video that stood still between the first two pictures looks like an effect
            one = picture(monitor)
            abortable_sleep(0.12, time.sleep, time.monotonic)
            two = picture(monitor)
            if one is None or two is None or one.size != two.size:
                return None
            by_itself = moving_places(one, two, parts(two.size))
            return True if any(not touches(r, by_itself) for r in seen) else None
        if here:
            return LITTLE
        if time.monotonic() > end:
            return None if moving else False
        if abortable_sleep(0.05, time.sleep, time.monotonic):
            return None


def drives(ctx: ToolContext) -> bool:
    """May the pointer go somewhere now, before the step itself, without asking? Not where ALICE has one of her own: nothing lights up
    under it, and to lie over a thing it would have to be the user's (alice/modes/own/hand.py `hovers`)."""
    from alice.modes import own, step_confirm
    from alice.modes.policy import current_mode

    return current_mode(ctx) == "drive" and not step_confirm.active(ctx) and own.hand_for(ctx) is None


# ------------------------------------------------------------------ the input itself
class _Stopped(Exception):
    pass


class Slid(why.Failed):
    """The thing slid away in the last moment. Nothing was sent."""


class _TakenOver(Exception):
    """The user has taken the mouse or the keyboard."""


class _Skipped(Exception):
    """"Ask before each step": the user didn't allow this one, or has to be asked aloud."""


def _rest(ctx: ToolContext, till: float) -> None:
    """Wait for a moment on the clock; Stop, double Esc and the user's own hand end it at once."""
    while (left := till - time.monotonic()) > 0:
        _go_on(ctx)
        time.sleep(min(left, 0.02))
    _go_on(ctx)


def _moment(ctx: ToolContext, seconds: float) -> None:
    """`_rest` for a millisecond or two. Windows' monotonic clock goes in steps of 16 ms (before Python 3.13): by that one, 1.5 ms on
    each corner of a drawing were 16, and a cat took 11 s instead of 5."""
    till = time.perf_counter() + seconds
    while (left := till - time.perf_counter()) > 0:
        _go_on(ctx)
        time.sleep(min(left, 0.02))
    _go_on(ctx)


def _go_on(ctx: ToolContext) -> None:
    from alice.modes import drive

    if drive.monitor.taken:  # first: their hand may have stopped everything, and then that is the reason to be told
        raise _TakenOver
    if ctx.cancelled():
        raise _Stopped


def rounded(points: list[tuple[int, int]], between: int = 8) -> list[tuple[int, int]]:
    """The points joined by a curve that goes through each of them (Catmull-Rom): a model draws a lemon with a dozen
    points, and nobody wants to see the corners. A line that ends where it began is closed without a corner too."""
    if len(points) < 3:
        return points
    closed = abs(points[0][0] - points[-1][0]) + abs(points[0][1] - points[-1][1]) <= 4
    before, after = (points[-2], points[1]) if closed else (points[0], points[-1])
    p = [before, *points, after]
    out = [points[0]]
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):
        for i in range(1, between + 1):
            t = i / between
            out.append(tuple(round(0.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t  # type: ignore[arg-type]
                                          + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t ** 3)) for k in (0, 1)))
    return out


def along(points: list[tuple[int, int]], count: int) -> Iterator[tuple[int, int]]:
    """`count` places evenly spread over the line through the points, corners included, so that a hand-drawn curve
    is drawn at one speed whatever the distance between its points."""
    lengths = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if not total:
        yield points[-1]
        return
    done = 0.0
    for a, b, length in zip(points, points[1:], lengths):
        n = max(1, round(count * length / total)) if length else 0
        for i in range(1, n + 1):
            yield round(a[0] + (b[0] - a[0]) * i / n), round(a[1] + (b[1] - a[1]) * i / n)
        done += length


def _glide(ctx: ToolContext, points: list[tuple[int, int]], seconds: float, move: Any) -> None:
    count = max(len(points) - 1, round(seconds / FRAME))
    start = time.monotonic()
    for n, (x, y) in enumerate(along(points, count), 1):
        move(x, y)
        _rest(ctx, start + seconds * min(1.0, n / count))


def _visit(ctx: ToolContext, pg: Any, step: Step, pace: Pace) -> None:
    """An app joins the places in which it finds the pointer with straight lines: what counts for a drawing is that it gets
    every corner, not that the pointer moves evenly (alice/tools/pace.py)."""
    # Another hand than the real mouse has its own way. Her own on Windows passes on what it doesn't know, its name too
    every = pace.every and getattr(pg, "__name__", "") == "pyautogui" and getattr(pg, "own", False) is not True
    for x, y in step.points[1:]:
        if every:
            pg.failSafeCheck()
            pacing.every_move(x, y)
        else:
            pg.dragTo(x, y, button=step.button, mouseDownUp=False, _pause=False)
        for _ in range(pace.frames):
            pacing.next_frame()
            if ctx.cancelled():
                raise _Stopped
        _moment(ctx, pace.seconds)  # from now: catching up after a hitch would rush past the next corners


def _drag(ctx: ToolContext, pg: Any, step: Step) -> None:
    from alice.safety.killswitch import held_tracker, lift, mouse_button_held

    seconds, carried = DRAG if step.seconds is None else step.seconds, False
    pg.moveTo(*step.points[0], _pause=False)
    was = step.carry.before() if step.carry is not None else None
    with mouse_button_held(step.button):  # an abort lifts the button by itself
        mouse.press(pg, step.button)
        try:
            _rest(ctx, time.monotonic() + step.press)
            if step.corners is not None:
                _visit(ctx, pg, step, step.corners)
            else:
                _glide(ctx, step.points, seconds,  # dragTo without a press of its own: on a Mac a move is not a drag
                       lambda x, y: pg.dragTo(x, y, button=step.button, mouseDownUp=False, _pause=False))
            if step.carry is not None:
                x, y = step.points[-1]
                carried = step.carry.hold(step.number, step.grip, lambda till: _rest(ctx, till), lambda px: pg.dragTo(
                    x - px, y, button=step.button, mouseDownUp=False, _pause=False), was, (x, y))
            else:
                _rest(ctx, time.monotonic() + step.grip)
        except (_Stopped, _TakenOver):  # let go here it would drop wherever the pointer is: Esc takes the drag back first
            if step.button in held_tracker.held_mouse_buttons:  # double Esc has lifted it already
                with suppress(Exception):  # the button comes up whatever Esc does
                    _key(ctx, "escape", None)
            raise
        finally:
            lift(pg, step.button, _pause=False)
    if carried and step.carry is not None:
        step.carry.put_down(lambda till: _rest(ctx, till))


def _hold(ctx: ToolContext, pg: Any, at: tuple[int, int] | None, button: str, seconds: float) -> None:
    from alice.safety.killswitch import lift, mouse_button_held

    if at is not None:
        pg.moveTo(*at, _pause=False)
    with mouse_button_held(button):
        mouse.press(pg, button)
        try:
            _rest(ctx, time.monotonic() + seconds)
        finally:
            lift(pg, button, _pause=False)


def _key(ctx: ToolContext, keys: str, seconds: float | None) -> None:
    from alice.tools.computer import press_keys, press_keys_game

    # Scan codes on Windows: a game reads nothing else, and every other app takes them too.
    if seconds:
        press_keys_game(keys, seconds, rest=lambda s: _rest(ctx, time.monotonic() + s))
    elif sys.platform == "win32":
        press_keys_game(keys, 0.03)
    else:
        press_keys(keys)


def _send(ctx: ToolContext, pg: Any, step: Step) -> None:
    """One stroke."""
    if step.do in CLICKS:
        button, clicks = CLICKS[step.do]
        button = step.button if step.button != "left" else button
        x, y = step.points[0]
        if step.here or button in mouse.SIDE:
            if not step.here:
                pg.moveTo(x, y, _pause=False)
            for i in range(clicks):
                _rest(ctx, time.monotonic() + (0.06 if i else 0.0))
                _hold(ctx, pg, None, button, step.seconds or held.TAKES)
        elif step.seconds and clicks == 1 and not (step.seconds <= SHORT and getattr(pg, "own", False) is True):  # her own click comes whole
            _hold(ctx, pg, (x, y), button, step.seconds)
        else:
            pg.click(x, y, clicks=clicks, button=button, interval=0.06 if clicks > 1 else 0.0, _pause=False)
    elif step.do == "drag":
        _drag(ctx, pg, step)
    elif step.do == "move":
        button = next((held.button(k) for k in step.hold if held.button(k)), "")

        def move(x: int, y: int) -> None:
            if button:  # on a Mac a move with a button down is another event than a move
                pg.dragTo(x, y, button=button, mouseDownUp=False, _pause=False)
            else:
                pg.moveTo(x, y, _pause=False)

        if step.by is not None:
            _nudge(ctx, pg, step.by, DRAG if step.seconds is None else step.seconds, button)
        elif len(step.points) == 1:
            move(*step.points[0])
        else:
            _glide(ctx, step.points, DRAG if step.seconds is None else step.seconds, move)
    elif step.do == "scroll":
        pg.moveTo(*step.points[0], _pause=False)
        if step.sideways:
            mouse.sideways(pg, step.amount)
            return
        pg.scroll(-step.amount * {"win32": 120, "darwin": 5}.get(sys.platform, 1), _pause=False)
    elif step.do == "key":
        _key(ctx, step.keys[0], step.seconds)


def _nudge(ctx: ToolContext, pg: Any, by: tuple[int, int], seconds: float, button: str) -> None:
    """Many small moves that come to exactly this much."""
    count = max(1, round(seconds / FRAME))
    start, gone = time.monotonic(), (0, 0)
    for n in range(1, count + 1):
        now = round(by[0] * n / count), round(by[1] * n / count)
        if now != gone:
            mouse.nudge(pg, now[0] - gone[0], now[1] - gone[1], button)
            gone = now
        _rest(ctx, start + seconds * n / count)


def _played(keys: list[str]) -> None:
    """Arrow keys both ways make this window a game: a direction the user says next is a key of it (reflex/play.py)."""
    from alice.reflex import instant, play

    if any(k in play.ARROWS for k in keys) and (window := instant.front_window()) is not None:
        play.played(window.title or "", keys)


_CHATS = r"(?:whatsapp|telegram|discord|slack|signal|messenger|microsoft teams|(?:ms-)?teams|instagram)"
_CHAT_APP = re.compile(rf"^{_CHATS}\b")
_CHAT_PAGE = re.compile(rf"(?:^|[|•·–—-] |\(\d+\) ){_CHATS}\b")


def in_a_chat() -> bool:
    """Is a messenger in front, its app or its page? Enter sends there, so a message of two lines went out as two."""
    from alice.reflex import instant
    from alice.reflex.target import norm

    window = instant.front_window()
    if window is None:
        return False
    title = norm(window.title or "").strip()
    if instant._is_browser(window):
        return _CHAT_PAGE.search(title) is not None
    return _CHAT_APP.match(norm(getattr(window, "process", "") or "").strip()) is not None


def type_out(text: str, soft: int = 0) -> None:
    """Characters as they are, on any keyboard layout and without the clipboard; a new line is Enter. `soft`: in so many of the first
    characters it is Shift+Enter, which begins a line and sends nothing."""
    from alice.tools.computer import press_keys, send_unicode, type_text

    at = -1  # of the line break before this line
    for n, line in enumerate(text.replace("\r\n", "\n").split("\n")):
        if n:
            press_keys("shift+enter" if at < soft else "enter")
        at += len(line) + 1
        if line and not (all(ord(c) < 0x10000 for c in line) and send_unicode(line, PACE)):
            type_text(line, interval=0.0)


# ------------------------------------------------------------------ watching
def watch(ctx: ToolContext, screen: Region, seconds: float) -> tuple[list[tuple[float, Any]], int]:
    """What the screen showed for `seconds`, one picture for each change: tiles that light up for half a second stand
    between two pictures of the stream. Returns (seconds after the start, picture) and how many changes there were."""
    from alice.reflex.close_up import capture

    start = time.monotonic()
    out: list[tuple[float, Any]] = []
    last = None
    while True:
        t = time.monotonic() - start
        img = capture(screen)
        small = img.convert("L").resize((160, max(1, round(160 * img.height / img.width))))
        if last is None or _differs(small, last):
            out.append((t, img.resize((640, max(1, round(640 * img.height / img.width))))))
            last = small
        if t >= seconds:
            break
        _rest(ctx, start + min(seconds, t + WATCH_EVERY))
    return out, len(out) - 1


def _differs(a: Any, b: Any) -> bool:
    from PIL import ImageChops

    # Pixels that changed clearly, not the mean: one small tile that lights up is what this is for.
    hist = ImageChops.difference(a, b).histogram()
    return sum(hist[24:]) >= 6


def sheet(frames: list[tuple[float, Any]]) -> str:
    """The pictures side by side with their times, as one JPEG (base64)."""
    import base64
    import io
    import math

    from PIL import Image, ImageDraw

    if len(frames) > WATCH_MAX:  # evenly picked, the first and the last among them
        frames = [frames[round(i * (len(frames) - 1) / (WATCH_MAX - 1))] for i in range(WATCH_MAX)]
    cols = math.ceil(math.sqrt(len(frames)))
    w, h = frames[0][1].size
    out = Image.new("RGB", (cols * w, math.ceil(len(frames) / cols) * (h + 18)), "white")
    d = ImageDraw.Draw(out)
    for n, (t, img) in enumerate(frames):
        x, y = n % cols * w, n // cols * (h + 18)
        d.text((x + 4, y + 3), f"{n + 1}: {t:.1f} s", fill="black")
        out.paste(img, (x, y + 18))
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


# ------------------------------------------------------------------ following
def _patch(screen: Region, x: int, y: int, reach: int) -> tuple[Any, int, int]:
    """The screen round a point, and where its corner is."""
    from alice.reflex.close_up import capture

    left, top = max(screen.left, x - reach), max(screen.top, y - reach)
    right, bottom = min(screen.left + screen.width, x + reach), min(screen.top + screen.height, y + reach)
    return capture(Region(left, top, max(1, right - left), max(1, bottom - top))), left, top


def _blob(img: Any, colour: tuple[int, ...], x: int, y: int) -> tuple[int, int, int] | None:
    """(x, y, size) of the thing in `colour` nearest to (x, y) in the picture: its connected pixels, so that another one
    of the same colour doesn't pull the pointer away. Looked for at a third of the size, which is plenty for a pointer."""
    from PIL import Image

    k = 3
    small = img.resize((max(1, img.width // k), max(1, img.height // k)), Image.Resampling.NEAREST)
    w, h = small.size
    raw = small.convert("RGB").tobytes()
    r, g, b = colour
    alike = {i for i in range(w * h) if abs(raw[3 * i] - r) <= ALIKE and abs(raw[3 * i + 1] - g) <= ALIKE
             and abs(raw[3 * i + 2] - b) <= ALIKE}
    if not alike:
        return None
    cx, cy = x // k, y // k
    seed = min(alike, key=lambda i: (i % w - cx) ** 2 + (i // w - cy) ** 2)
    todo, found = [seed], {seed}
    while todo:
        i = todo.pop()
        for j in (i - 1 if i % w else -1, i + 1 if i % w < w - 1 else -1, i - w, i + w):
            if j in alike and j not in found:
                found.add(j)
                todo.append(j)
    return (round(sum(i % w for i in found) / len(found) * k), round(sum(i // w for i in found) / len(found) * k), len(found))


def _has_gone_to(ctx: ToolContext, screen: Region, x: int, y: int,
                 colour: tuple[int, ...]) -> tuple[int, int, tuple[int, ...]] | None:
    """Where the thing of this colour is now, and its colour as the screen has it. The point is from the picture the model saw, a second or two old, and
    what is worth following has left it since: the nearest spot in roughly that colour that moves, else one that doesn't."""
    from PIL import Image

    from alice.reflex.close_up import capture

    k = 4

    def look() -> tuple[bytes, int, int]:
        img = capture(screen)
        small = img.resize((max(1, img.width // k), max(1, img.height // k)), Image.Resampling.NEAREST).convert("RGB")
        return small.tobytes(), *small.size

    before, w, h = look()
    _rest(ctx, time.monotonic() + 0.1)
    now, *_size = look()
    r, g, b = colour
    alike = [i for i in range(w * h) if abs(now[3 * i] - r) <= ROUGHLY and abs(now[3 * i + 1] - g) <= ROUGHLY
             and abs(now[3 * i + 2] - b) <= ROUGHLY]
    moving = [i for i in alike if max(abs(now[3 * i + c] - before[3 * i + c]) for c in range(3)) > ALIKE]
    if not alike:
        return None
    cx, cy = (x - screen.left) // k, (y - screen.top) // k
    i = min(moving or alike, key=lambda i: (i % w - cx) ** 2 + (i // w - cy) ** 2)
    return *_inside(screen, screen.left + i % w * k + k // 2, screen.top + i // w * k + k // 2), tuple(now[3 * i:3 * i + 3])


def follow(ctx: ToolContext, pg: Any, screen: Region, x: int, y: int, seconds: float, slack: float,
           named: tuple[int, ...] | None = None) -> str:
    """Keep the pointer on the thing at (x, y) while it moves, by its colour. The model sees one picture a second, far too
    few for this, so it only says which one. Ends early when it is gone, or when the user moves the mouse."""
    from alice.modes import drive
    from alice.tools.computer import mouse_position

    known = _has_gone_to(ctx, screen, x, y, named) if named is not None else None
    if known is not None:
        x, y = known[:2]
    img, left, top = _patch(screen, x, y, REACH)
    near = img.convert("RGB").crop((x - left - 2, y - top - 2, x - left + 3, y - top + 3))
    # Not from the picture where it was found by its colour: it may have left that spot again.
    colour = known[2] if known is not None else tuple(sorted(c)[len(c) // 2] for c in (list(ch.tobytes()) for ch in near.split()))
    blob = _blob(img, colour, x - left, y - top)
    size = blob[2] if blob else 1
    start, seen, dx, dy = time.monotonic(), time.monotonic(), 0, 0
    pg.moveTo(x, y, _pause=False)
    put = (x, y)
    while (now := time.monotonic()) - start < seconds:
        at = mouse_position()
        if at is not None and max(abs(at[0] - put[0]), abs(at[1] - put[1])) > slack:
            drive.monitor._take("the mouse moved", moved=True)  # as any takeover: paused or stopped, as they set it
            raise _TakenOver
        img, left, top = _patch(screen, x + dx, y + dy, REACH)
        blob = _blob(img, colour, x + dx - left, y + dy - top)
        if blob is None or blob[2] < size * 0.25:
            if now - seen > 0.7:
                return f"it was lost after {now - start:.1f} s; the pointer is where it was last seen"
            _rest(ctx, now + FRAME)
            continue
        seen = now
        nx, ny = left + blob[0], top + blob[1]
        dx, dy = max(-60, min(60, nx - x)), max(-60, min(60, ny - y))  # it goes on about as fast as just now
        x, y = nx, ny
        put = _inside(screen, x, y)
        pg.moveTo(*put, _pause=False)
        _rest(ctx, now + FRAME)
    return f"followed it for {seconds:.0f} s"


# ------------------------------------------------------------------ the tool
@dataclass
class Call:
    """What the steps of one call share."""

    grip: held.Grip
    check: stale.Check | None  # None: the caller has looked itself (alice/tools/pointed.py)
    plan: list[Step]
    screen: Region
    monitor: int
    planned: bool
    judge: bool = True
    hand: Any = None  # ALICE's own mouse and keyboard, where she has them (alice/modes/own/)
    clicked: tuple[int, int] | None = None  # where the last click went, for the text after it
    just_clicked: bool = False  # ...and nothing was typed since
    drawing: bool = False  # the last step drew a line
    before: Any = None  # the screen before the step in front of a `wait`
    typed: str = ""  # what is known of the last text (alice/tools/typed.py)
    look: stale.Look | None = None  # for the first press: the place as it was when it was last checked (alice/tools/pointed.py)
    found: tuple[int, int] | None = None  # where the thing that had slid is now
    strict: bool = True  # it does not go out when the thing has slid away since
    dropped: float = 0.0  # when she dropped something
    lent: bool = False  # the user's own pointer lies on something for her: the step before was a `move`
    again: bool = False  # one round of many: each is about the place, whatever lies there by now
    seen: list[tuple[float, Any]] = field(default_factory=list)

    def landing(self, step: Step, n: int, first: bool, aimed: bool = False) -> None:
        """Right before a step goes out: is there still what it was chosen for? `aimed`: what stands beside it has been looked at."""
        if self.check is None or step.on and step.points:  # by its name: it was found there a moment ago
            return
        if step.do in ("key", "type"):
            if (self.hand is None or not self.hand.types_elsewhere()) and self.check.keyboard():
                raise why.Failed(stale.FRONT, why.WRONG_WINDOW)
        elif step.do in (*CLICKS, "drag") and not step.here and (first or not step.every):  # a melody has no time to look, and lights up by itself
            line = step.do == "drag" and len(step.points) > 2  # of a drawing only the first is looked at: the others go on in it
            for p in dict.fromkeys((step.points[0], step.points[0] if line else step.points[-1])):
                if wrong := self.check.landing(*p, pixels=not (line and self.drawing) and p != self.found, click=step.do in CLICKS and not aimed):
                    raise why.Failed(stale.told(wrong, n, len(self.plan)), why.WRONG_WINDOW if wrong == stale.WINDOW else why.CHANGED)

    def aim(self, stroke: Step, n: int) -> bool:
        """For a click: the thing it was chosen for may have slid since the picture. When it can be told where to, it is pressed there.
        True: this place needs no second look at what stands beside it."""
        if self.check is None or stroke.do not in CLICKS or stroke.on or stroke.here or stroke.every:
            return False
        at = stroke.points[0]
        gone = self.check.gone(*at)
        if isinstance(gone, tuple) and not (stroke.times > 1 or self.again or self._more_than_once(at)) and stale.window_under(*gone) == self.check.windows.get(at, 0):
            stroke.points = [gone]
            self.check.expect([gone])
            self.found = at = gone
        elif gone is not None:
            raise why.Failed(stale.told(stale.LOOKS, n, len(self.plan)), why.CHANGED)
        if self.check.looked is not None:
            self.look = stale.Look(self.check, *at)
        return True

    def ready(self, stroke: Step) -> stale.Look | None:
        """The place of a click as it is now that it was checked: right before the press, during it and after it it is compared with this.
        Not where only the place counts, or the beat."""
        look, self.look = self.look, None
        if stroke.do not in CLICKS or stroke.every or stroke.times > 1 or stroke.here or self.again or self.planned:
            return None
        at = stroke.points[0]
        if look is not None and look.at == at:
            return look
        return stale.Look(self.check, *at) if self.check is not None and not self._more_than_once(at) else None

    def _more_than_once(self, at: tuple[int, int]) -> bool:
        """A swipe, a button pressed three times: there it is the place that counts."""
        return sum(s.do in (*CLICKS, "drag") and p == at for s in self.plan for p in (s.points if s.do in CLICKS else s.points[:1])) > 1

    def follow(self, stroke: Step) -> bool:
        """Her earlier steps may have made the next thing slide: the cards below a card she took close up. Not for a place that is
        used more than once (a swipe, a button pressed three times): there it is the place that counts. True: it has slid, and the
        stroke goes there."""
        self.found = None
        if self.check is None or self.again or self.planned or stroke.every or stroke.times > 1 or stroke.here or stroke.on or stroke.do not in (*CLICKS, "drag") or len(stroke.points) > 2:
            return False
        at = stroke.points[0]
        if self._more_than_once(at):
            return False
        if (soon := self.dropped + CLOSES_UP - time.monotonic()) > 0 and self.check.shows(*at):  # not on an empty page: lines go on at once
            time.sleep(soon)
        if (now := self.check.followed(*at)) is None:
            return False
        self.check.expect([now])
        self.found = now
        stroke.points = [now, *stroke.points[1:]]
        return True

    def did(self, step: Step) -> None:
        if self.check is not None:
            self.check.did(step.points if step.do in (*CLICKS, "drag") or step.hold else [])
        if step.do in (*CLICKS, "drag"):
            self.clicked, self.just_clicked = step.points[-1], True
            self.drawing = step.do == "drag" and len(step.points) > 2
            self.dropped = time.monotonic() if step.do == "drag" and not self.drawing else 0.0
        elif step.do == "key":  # tab, enter, ctrl+f: the keyboard may be somewhere else now
            self.clicked, self.just_clicked = None, False
        elif step.do == "type":
            self.just_clicked = False


class Hands(Tool):
    name = "hands"
    description = (
        "Executes a sequence of mouse and keyboard steps in ONE call, at the points you see.\n"
        "- For what has no name to click: drags, games, canvas, maps, sliders, a melody, many clicks "
        "or keys in a row. One named button or link: reflex. A drawing: sketch.\n"
        "- Every call costs two seconds in which nothing happens: whenever you can predict the "
        "outcome of several steps ahead, hand them all over, e.g. click a field, type into it, press "
        "Enter.\n"
        "- What only comes up later has no point yet: give its name as `on`; it is waited for and "
        "found then.\n"
        "- `see` says what must be there after a step; if it isn't, the rest is not done and you get "
        "the picture. Use it before typing into a field and after a step that changes the screen.\n"
        "- The same again and again: repeat. Work that has to go on without a pause: more.\n"
        "Points are [y, x], each 0-1000 of the newest screen picture, y first."
    )
    parameters = obj({
        "steps": {"type": "array", "description": f"At most {MAX_STEPS}, done in order.", "items": {
            "type": "object", "properties": {
                "do": {"type": "string", "enum": list(DOES), "description":
                       "click/double_click/triple_click/right_click: on each of the points, one after another. drag: press at the first "
                       "point, go through the others, let go at the last; two points move a thing, more draw a line."
                       " move: the pointer only. scroll: over the point. key: press keys. type: text into "
                       "the field that has the keyboard. wait: `seconds`, or better `until` something is so. press / release: `keys` (also 'left_button') go down, or come up again, as steps of their own with others between them; with a point it goes there first. follow: keep the pointer on the moving thing at the point; give its colour, for it has moved on since the picture. watch: look at "
                       "the screen and get a picture of every change, for things that show only briefly."},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                           "description": "[[y, x], ...]"},
                "on": {"type": "string", "description": "Instead of points: the name of the thing as it is written there, or will be: a button, a field, "
                       "a menu entry, a file. For type: this field is clicked first. With one point too when several are called so."},
                "to": {"type": "string", "description": "For drag with on: the name of what it is dropped on."},
                "see": {"type": "string", "description": "A name or words that are on the screen once this step has worked. Only then the next step is done."},
                "curve": {"type": "boolean", "description": "For drag: a smooth curve through the points instead of straight lines "
                                                            "with corners. For anything round; about 12 points for a closed shape."},
                "keys": {"type": "string", "description": "For key: one key or combination, or several separated by spaces, "
                                                          "pressed in order: 'right', 'ctrl+z', 'up up left'."},
                "text": {"type": "string", "description": "For type: a new line presses Enter. For wait: the name to wait for, as written there."},
                "seconds": {"type": "number", "description": "Leave it out unless it matters. drag, move: how long the way takes "
                                                             "(0.35 without it, which is right for nearly every line). click, key: only to hold it down that long, never for a "
                                                             "plain click or key. wait, watch, follow: how long."},
                "by": {"type": "array", "items": {"type": "number"}, "description": "For move without points: [down, right] from where the pointer is, in "
                       "thousandths of the picture, a minus is up or left. For games and 3D programs that catch the pointer to look round."},
                "here": {"type": "boolean", "description": "For a click or a scroll without points: where the pointer is, without moving it."},
                "amount": {"type": "integer", "description": "For scroll: notches, positive down, negative up. Default 5."},
                "sideways": {"type": "boolean", "description": "For scroll: to the right, with a minus to the left. To zoom: hold ctrl."},
                "button": {"type": "string", "enum": list(BUTTONS), "description": "For drag and click. back and forward are the buttons at the side."},
                "hold": {"type": "string", "description": "Keys or a mouse button that stay down during this step: 'shift' while a line is dragged, "
                                                          "'ctrl' while several things are clicked, 'w', 'right_button' while the mouse moves. Steps "
                                                          "after each other that name the same don't let it go in between."},
                "until": {"type": "string", "enum": list(until.KINDS), "description": "For wait, instead of guessing seconds: there / gone = the window or thing "
                          "called `text` has come / is gone; change = anything on the screen changed; still = the page has loaded and rests. "
                          "seconds is then the most it waits (10). Steps after it go out the moment it is so, and not at all if it never is."},
                "colour": {"type": "string", "description": "For follow: the thing's colour, #rrggbb."},
                "times": {"type": "integer", "description": "Do the step this many times."},
                "every": {"type": "number", "description": "With times, or with several points or keys: seconds from one "
                          "to the next, kept exactly (a beat, a melody)."},
            }, "required": ["do"]}},
        "expect": {"type": "string", "description": "What will be seen on the screen if it works, in a few words. Not needed in a game."},
        "repeat": {"type": "object", "description": "Do all the steps again and again, without a pause.", "properties": {
            "times": {"type": "integer", "description": "How often in all. For 'until I say stop': 10000."},
            "until": {"type": "string", "enum": ["there", "gone"], "description": "Or until the thing called `text` has come, or is gone."},
            "text": {"type": "string", "description": "The name it goes by there"}}},
        "more": {"type": "boolean", "description": "More steps follow in your next call: these go on while you write them."},
        "instead": {"type": "boolean", "description": "Only while steps still go on: drop what is left of them and do these. Without it new ones "
                                                      "come after them. No steps at all: let it go on and get the next picture."},
    }, [])
    risk = COMPUTER

    def summary(self, args: dict[str, Any]) -> str:
        steps = args.get("steps")
        does = [str(s.get("do") or "?") for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []
        return ", ".join(does[:6]) + (f" (+{len(does) - 6})" if len(does) > 6 else "")

    def run(self, ctx: ToolContext, steps: Any = None, expect: str = "", repeat: Any = None, more: Any = None, instead: Any = None) -> ToolResult:
        from alice.modes.background import quiet
        from alice.modes.policy import guard
        from alice.tools import going_on, stretch

        live = stretch.now(ctx)
        if not steps and (it := live or stretch.ended(ctx)) is not None:
            return it.answer()
        if live is None and (it := stretch.ended(ctx)) is not None and it.error is not None:
            return it.answer()  # it went wrong, and these steps were written without knowing it
        if not steps and going_on.now(ctx) is not None:  # a tune that is being played
            return going_on.wait(ctx, stretch.LOOK)
        if not isinstance(steps, list) or not steps:
            raise ToolError("steps is a list of steps, e.g. [{\"do\": \"click\", \"points\": [[500, 500]]}]")
        if len(steps) > MAX_STEPS:
            raise ToolError(f"at most {MAX_STEPS} steps in one call; send the first ones and look at the result")
        if (pressed := quiet.media_keys(ctx, self.name, quiet.media_call("hands", {"steps": steps, "repeat": repeat, "more": more}))) is not None:
            return pressed
        guard(ctx, self.name, "hands")
        screen, monitor = pictured(ctx)
        plan = read_plan(steps, screen)  # all are checked before the first is sent
        if keys := [s.on for s in plan if s.do == "click" and s.on]:
            from alice.tools import pointed

            if told := pointed.wrong_keys(ctx, keys):
                return ToolResult(told)
        bare = [p for s in plan if s.do in CLICKS and not s.on and not s.here for p in s.points]
        if bare and not getattr(ctx.state.get("agent"), "lasting", ""):
            from alice.tools import pointed

            if told := pointed.past_the_eye(ctx, bare, screen.height):
                return ToolResult(told)
        again = stretch.read_repeat(repeat)
        job = stretch.Job(steps, expect, again, (screen, monitor))
        if live is not None or again.times > 1 or again.until or more is True or job.seconds() > stretch.LONG:
            return stretch.go(self, ctx, live, job, more is True, instead is True)
        return self._run(ctx, plan, screen, monitor, expect=expect)

    def _run(self, ctx: ToolContext, plan: list[Step], screen: Region, monitor: int, judge: bool = True, expect: str = "",
             looked: bool = False, clicked: tuple[int, int] | None = None, again: bool = False, look: stale.Look | None = None, strict: bool = True) -> ToolResult:
        from alice.modes import own

        reason = needs_the_real_mouse(plan)
        with own.real_only(ctx, reason) if reason else nullcontext():
            named = [s.on for s in plan if s.do == "click" and s.on]
            res = self._steps(ctx, plan, screen, monitor, judge, expect, looked, clicked, again, look, strict)
            if named and res.text.startswith("done:"):
                from alice.tools import pointed

                pointed.keys_pressed(ctx, named)
            return res

    def _steps(self, ctx: ToolContext, plan: list[Step], screen: Region, monitor: int, judge: bool, expect: str, looked: bool,
               clicked: tuple[int, int] | None, again: bool, look: stale.Look | None, strict: bool) -> ToolResult:
        """`judge`: say whether the screen shows that it did something (alice/tools/pointed.py says it itself). `looked`: it has
        also made sure that the screen is still the one the point was chosen on, and `look` is how it was then. `clicked`: where the click right before this went."""
        from alice.modes import drive, dry_run, own
        from alice.reflex.verify import needs_gate, unverified, verify_visual, verified
        from alice.tools import computer
        from alice.tools.computer import _pyautogui

        ctx.state["last_outcome"] = None
        planned = dry_run.active(ctx)
        acts = [s for s in plan if s.do not in ("wait", "watch", "move", "follow") or s.hold]
        moved, carry = [(n, s) for n, s in enumerate(plan, 1) if s.do == "drag" and (len(s.points) == 2 or s.on)], Carry(
            look=partial(picture, monitor), shows=partial(shows_at, screen, monitor))
        for n, s in moved:
            s.carry, s.number = carry, n
        if moved:
            moved[0][1].grip = FIRST_GRIP
        hovers = judge and not planned and not again
        judge = judge and bool(acts) and not planned
        earlier = picture(monitor) if judge and needs_gate("click") else None
        before = picture(monitor) if earlier is not None else None
        pg = _pyautogui()
        if acts and not planned and own.hand_for(ctx) is None:  # a mouse left in a corner before the job is no emergency stop
            computer.unpark_mouse(screen.left + screen.width // 2, screen.top + screen.height // 2)
        started = time.monotonic()
        call = self._call(ctx, pg, plan, screen, monitor, planned, before, looked)
        call.clicked, call.judge, call.again, call.look, call.strict = clicked, judge, again, look, strict
        call.just_clicked = clicked is not None
        notes: list[str] = []
        try:
            for n, step in enumerate(plan, 1):
                if time.monotonic() - started > MAX_SECONDS:
                    notes.append(f"stopped after {n - 1} of {len(plan)} steps: this took {MAX_SECONDS:.0f} s; look, then go on")
                    break
                note = self._told(ctx, pg, call, n, step)
                if isinstance(note, ToolResult):
                    return note
                if note:
                    notes.append(note)
            if (end := plan[-1]).do == "move" and end.points and not end.hold and hovers:
                time.sleep(SHOWS)  # what opens under the pointer is to be in the picture that goes back
        finally:
            with drive.monitor.tag.ours():
                call.grip.let_go()
        seen = call.seen
        if planned:
            return ToolResult("\n".join(notes))
        said = f"done: {', '.join(s.describe() for s in plan[:12])}" + (" ..." if len(plan) > 12 else "")
        images: list[str] = []
        if seen:
            jpeg = sheet(seen)
            notes.append(f"{len(seen) - 1} {WATCHED}; the pictures are side by side with their times")
            eyes = ctx.state.get("close_looks")
            if isinstance(eyes, list):  # a live model gets it with this result (voice/one_model.py)
                eyes.append(jpeg)
            else:
                images.append(jpeg)
        if judge and call.typed == typed.IN and acts[-1].do == "type" and not carry.missed():
            ctx.state["last_outcome"] = verified("type", "the text is in the field")  # read there: no picture could tell it better
            notes.append(f"RESULT: {typed.LANDED} {expected(expect)}".rstrip())
        elif judge and before is not None:
            keyed = all(s.do in ("key", "type") for s in acts)
            changed = what_changed(monitor, earlier, before, REACT_KEYS if keyed else REACT,
                                   places(screen, [s for s in plan if s.do == "drag"]),  # a button lights up under the pointer too
                                   REST_PLAY if plays(acts) else REST)
            ctx.state["last_outcome"] = (unverified("click", "something there moves by itself, so only the picture can tell")
                                         if changed is None else verify_visual("click", changed=bool(changed)))
            line = f"{SEE} {expected(expect)}" if changed is None else f"{CHANGED} {expected(expect) or ASKED_FOR}"
            if changed is False:  # after keys, most often another window or no field had the keyboard
                line = f"{NOT_SEEN}: it was sent, but nothing on the screen changed." + (
                    " Click the game, window or field first, then send it again." if keyed else "") + (" " + expected(expect) if expect else "")
            if missed := carry.missed():
                line = f"{NOT_SEEN}: {missed}. {expected(expect)}"
                ctx.state["last_outcome"] = unverified("drag", missed)
            notes.append(line.rstrip())
        elif acts and not seen and judge:
            computer.settle_screen(monitor, max_wait=SETTLE)
        return ToolResult("\n".join([said, *(t for t in notes if t)]), images=images)

    @staticmethod
    def _call(ctx: ToolContext, pg: Any, plan: list[Step], screen: Region, monitor: int, planned: bool, before: Any, looked: bool) -> Call:
        from alice.modes import own

        call = Call(held.Grip(pg), None, plan, screen, monitor, planned, hand=own.hand_for(ctx))
        if looked or planned:
            return call
        check = stale.Check(ctx, screen, before)
        lands = [s for s in plan if s.do in (*CLICKS, "drag") and s.points and not s.on]
        spots = [p for s in lands for p in (s.points if s.do in CLICKS else (s.points[0], s.points[-1]))]
        if check.base is None and before is None and len(lands) > 1:
            check.start = picture(monitor)
        check.expect(spots)
        call.check = check
        return call

    def _told(self, ctx: ToolContext, pg: Any, call: Call, n: int, step: Step) -> str | ToolResult:
        """One step, and what stopped it in words that say how far the call got."""
        from alice import actionlog
        from alice.modes import drive
        from alice.safety import asked

        plan = call.plan
        named = bool(step.on) and not call.planned
        if n < len(plan) and plan[n].until in (until.CHANGE, until.STILL) and not call.planned:
            call.before = picture(call.monitor)
        try:
            if named:
                step = self._found(ctx, step, call, n)
            note = self._one(ctx, step, call, n)
            actionlog.log_screen("hands", asked.take_sends())  # now: a later step that fails must not lose what has gone out
            if step.see and not call.planned and isinstance(note, str):
                self._see(ctx, step, call)
            return note
        except pg.FailSafeException:
            raise why.Failed(self._far(n, plan, "the mouse is in a corner of the screen, the emergency stop: nothing more was sent"),
                             why.CORNER) from None
        except _Skipped as e:
            return ToolResult(self._far(n, plan, str(e)), why=why.NOT_ALLOWED)
        except _Stopped:
            raise why.Failed(self._far(n, plan, "the user stopped ALICE"), why.STOPPED) from None
        except _TakenOver:
            call.grip.let_go()  # it is up already; the user keeps the mouse for as long as they like
            try:
                drive.before_input(ctx)  # says which it is, and waits until they let go
            except ToolError as e:
                e.args = (self._far(n, plan, str(e)),)
                raise
            raise why.Failed(self._far(n, plan, "user_resumed: the user had the mouse for a moment. Look at the screen again, then go on."),
                             why.USER) from None
        except ToolError as e:
            e.args = (self._far(n, plan, str(e)),)  # the same kind of refusal, with how far it got
            raise

    def _found(self, ctx: ToolContext, step: Step, call: Call, n: int) -> Step:
        """The step with the place where the thing of that name is now. For text it is clicked first."""
        from alice.tools import by_name

        def where(name: str, near: tuple[int, int] | None, field: bool = False) -> tuple[int, int]:
            """`near`: the point that came with the name. What is there already needs no long wait, and what goes by another name
            for Windows is still at its point, if the screen there is what it was."""
            try:
                spot = by_name.find(name, call.screen, lambda s: _rest(ctx, time.monotonic() + s), call.hand, near, field,
                                    limit=by_name.LIMIT if near is None else min(NAMED, by_name.LIMIT))
            except by_name.NotThere as e:
                if near is not None:
                    if name.isdigit():  # the keys of a pad stand close together, and their names are the same in every language
                        from alice.tools import pointed

                        there = next((r[0] for r in pointed.under_awake(*near) if r[0].strip()), "").strip()
                        if there.isdigit() and there != name:
                            raise why.Failed(f"NOT RUN any further: at that point is '{there}', not '{name}'. Look at the newest picture and go on from there.",
                                             why.WRONG_TARGET) from None
                    call.landing(Step("click", [near]), n, True)
                    return near
                raise why.Failed(f"NOT RUN any further: {e}. Look at the newest picture and go on from there.", why.TOO_EARLY) from None
            return _inside(call.screen, spot.x, spot.y)

        if step.do == "type":
            at = where(step.on, step.points[0] if step.points else None, True)
            self._one(ctx, Step("click", [at], on=step.on, said=1), call, n)
            return replace(step, points=[], on="")
        first = [where(step.on, step.points[0] if step.points and step.do != "drag" else None)]
        if step.do == "drag":
            last = [where(step.to, None)] if step.to else step.points[-1:]
            step.points, step.said = [*first, *last], 2
        else:
            step.points, step.said = first, 1
        return step

    def _see(self, ctx: ToolContext, step: Step, call: Call) -> None:
        """What the model expected of this step has to be there, before the steps that were written for it are done."""
        came = until.wait(until.THERE, step.see, call.screen, lambda: picture(call.monitor), None, SEES, lambda s: _rest(ctx, time.monotonic() + s))
        if came is False:
            raise why.Failed(f'NOT RUN any further: you expected "{step.see[:80]}" after this step, and it did not come. Look at the newest picture: '
                             "did the step do something else?", why.TOO_EARLY)

    @staticmethod
    def _far(n: int, plan: list[Step], what: str) -> str:
        return what if len(plan) == 1 else f"{what}\n({n - 1} of {len(plan)} steps were done before it)"

    def _wait(self, ctx: ToolContext, step: Step, call: Call) -> str:
        from alice.modes import drive

        def pause(seconds: float) -> None:
            end = time.monotonic() + seconds
            while step.hold and (left := end - time.monotonic()) > 0:
                drive.monitor.arm()  # the user's hand is watched for as long as something is down
                _rest(ctx, time.monotonic() + min(left, AGAIN))
                call.grip.again()
            _rest(ctx, end)

        start = time.monotonic()
        if not step.until:
            end = start + (0.5 if step.seconds is None else step.seconds)
            while (left := end - time.monotonic()) > 0:
                pause(min(left, 5.0))
            return ""
        came = until.wait(step.until, step.text, call.screen, lambda: picture(call.monitor), call.before,
                          until.LIMIT if step.seconds is None else step.seconds, pause)
        waited, call.before = time.monotonic() - start, None
        if not came and step.until != until.STILL:
            raise why.Failed(until.told(step.until, step.text, waited, came), why.TOO_EARLY)
        if call.check is not None:  # this screen was waited for: what comes next is meant for it
            call.check.now(picture(call.monitor))
        return f"waited {waited:.1f} s" + ("" if came else ", and the screen did not come to rest")

    def _hold(self, ctx: ToolContext, step: Step, call: Call) -> None:
        """Take what this step holds, and let go of what only the one before held."""
        from alice.modes import drive
        from alice.telemetry import request
        from alice.tools.computer import mouse_position

        fresh = [k for k in step.hold if k not in call.grip.down]
        button = next((held.button(k) for k in fresh if held.button(k)), "")
        if not fresh and len(call.grip.down) == len(step.hold):
            return
        with ExitStack() as turns:
            if button:  # it is pressed where the way begins, or where the pointer is
                at = step.points[0] if step.points else mouse_position() or (0, 0)
                press = Step("click", [at], button=button)
                _gate(ctx, press)
                _not_her_own(press, call.hand)
                _off_limits(ctx, press, call.hand)
                turns.enter_context(drive.clear_of_bar(at))
            if fresh:
                _gate(ctx, Step("key", keys=["+".join(k for k in fresh if not held.button(k)) or "shift"]))
                if not step.points:
                    _not_her_own(Step("key"), call.hand)
                    _off_limits(ctx, Step("key"), call.hand)
            with drive.driving(ctx):
                request.acted(ctx)
                if button and step.points:
                    call.grip.pg.moveTo(*step.points[0], _pause=False)
                call.grip.change(step.hold)
        _rest(ctx, time.monotonic() + held.TAKES)

    def _press_or_release(self, ctx: ToolContext, step: Step, call: Call, n: int) -> None:
        """One half of a click or a drag, or of a key. With points: a press goes there first, and what is let go is carried there."""
        from alice.modes import drive
        from alice.telemetry import request
        from alice.tools.computer import _pyautogui, mouse_position

        there = Step("drag" if step.do == "release" else "click", step.points[:1], said=1)
        button = any(held.button(k) for k in (call.grip.down if step.do == "release" else step.hold) if (k in step.hold) != (k in call.grip.down))
        if step.points:
            _not_her_own(there, call.hand)
            _off_limits(ctx, there, call.hand)
            if button:
                call.landing(there, n, True)
            if step.do == "release" and button:  # what it is dropped on
                _gate(ctx, there)
            with drive.clear_of_bar(step.points[0]), drive.driving(ctx):
                request.acted(ctx)
                way = [mouse_position() or step.points[0], *step.points] if step.do == "release" else step.points[:1]
                _send(ctx, _pyautogui(), replace(step, do="move", points=way, hold=call.grip.down))
                if button:
                    _rest(ctx, time.monotonic() + GRIP)
        self._hold(ctx, step, call)
        call.did(there if step.points else step)

    def _one(self, ctx: ToolContext, step: Step, call: Call, n: int = 1) -> str:
        from alice.modes import drive, own
        from alice.modes.dry_run import intercept
        from alice.tools.computer import mouse_position

        screen, seen, planned = call.screen, call.seen, call.planned
        if step.do in ("wait", "watch") and planned:
            return ""
        if step.do == "wait" and not step.hold:
            self._hold(ctx, step, call)
            return self._wait(ctx, step, call)
        if step.do == "watch" and call.grip.down == step.hold:  # what is down stays down; to take something is an input (below)
            frames, _changes = watch(ctx, screen, 3.0 if step.seconds is None else step.seconds)
            offset = seen[-1][0] if seen else 0.0
            seen += [(offset + t, img) for t, img in frames]
            return ""
        spot = step.points[0] if step.points else None
        target = "" if step.said < 2 else f"{step.said} points"
        if step.hold:
            target = f"{target} holding {'+'.join(step.hold)}".strip()
        skipped = intercept(ctx, self.name, step.do, target=target, text=step.text, keys=" ".join(step.keys), point=spot)
        if skipped is not None:
            if planned:
                return skipped
            raise _Skipped(skipped)
        if step.here:  # where that is, for the gate and for whose window it is
            step.points = [mouse_position() or (0, 0)]
        if step.do in ("press", "release"):
            self._press_or_release(ctx, step, call, n)
            return ""
        if step.hold and step.do in (*CLICKS, "drag"):  # before a key goes down that would be up again at once
            call.landing(step.strokes()[0], n, True)
        self._hold(ctx, step, call)
        if step.do in ("wait", "watch"):
            call.did(step)
            return self._wait(ctx, step, call) if step.do == "wait" else self._one(ctx, step, call, n)
        pace = drive.speed(ctx.config)
        # Only the slow speed waits until the user has seen the pointer: here the model has already chosen every step.
        pause = pace.preview if pace == drive.SPEED_PROFILES["deliberate"] else 0.0
        note, hand, beat = "", own.hand_for(ctx), [time.monotonic()]
        for i, stroke in enumerate(step.strokes()):
            for turn in range(AGAINS + 1):
                try:
                    note = self._stroke(ctx, step, replace(stroke, points=list(stroke.points)), call, n, i, hand, pause, beat)
                    break
                except Slid:
                    if turn == AGAINS or call.check is None:  # without one the caller has looked, and looks again itself
                        raise
                    call.check.forget()
        if step.do == "key":
            _played(step.keys)
        return note

    def _stroke(self, ctx: ToolContext, step: Step, stroke: Step, call: Call, n: int, i: int, hand: Any, pause: float, beat: list[float]) -> str:
        """`beat`: when the first stroke of the step went out. Slid: the thing moved away in the last moment, and nothing was pressed."""
        from alice.hud import views
        from alice.modes import drive, own
        from alice.telemetry import request
        from alice.tools.computer import _pyautogui

        # Where it has followed the thing to is no place of the model's picture: to look there once more would move it on a second time
        aimed, note, screen = call.follow(stroke) or call.aim(stroke, n), "", call.screen
        at = stroke.points[0] if stroke.points else None
        with views.Aim(*(at or (0, 0)), step.do, on=at is not None) as aim, ExitStack() as turns:
            _gate(ctx, stroke)  # right before each: an earlier one may have put another button in that place
            _not_her_own(stroke, hand)
            _off_limits(ctx, stroke, hand)
            clear = drive.clear_of_bar(stroke.points[0], stroke.points[-1]) if stroke.points and step.do != "move" else nullcontext()
            turns.enter_context(clear)  # before the wait: looking for the bar takes a moment, and a melody has none to give
            gap = time.monotonic() + (GAP if i else 0.0)
            if not (step.hold and not i):
                call.landing(stroke, n, not i, aimed)  # it takes about half of the gap
            look = call.ready(stroke)
            if look is not None and hand is not None:
                look.compare()
            # Also before the first: Stop may have come while the user was asked
            _rest(ctx, beat[0] + i * step.every if step.every else gap)
            aim.settle(pause)
            if step.do == "type":
                note = self._type(ctx, stroke, call)
                call.did(stroke)
                return note
            with drive.driving(ctx):
                request.acted(ctx)
                if not i:
                    beat[0] = time.monotonic()  # the beat counts from the first one, not from the checks before it
                if step.do == "follow":
                    def followed(x: int, y: int, colour: Any) -> str:
                        own.hovers(x, y)
                        return follow(ctx, _pyautogui(), screen, x, y, 5.0 if step.seconds is None else step.seconds,
                                      max(DRIFT, drive.tolerance(ctx.config)), colour)

                    note = own.stroke(partial(followed, *stroke.points[0], stroke.colour))
                else:
                    if look is not None and call.strict and (what := look.slid()):
                        raise Slid(stale.told(stale.WINDOW if what == stale.WINDOW else stale.LOOKS, n, len(call.plan)), why.CHANGED)
                    # What opened under the user's pointer is pressed with it too: it closes when another one comes by
                    with own.real() if call.lent and step.do in CLICKS else nullcontext(), own.while_it_stands(look):
                        try:
                            own.stroke(partial(self._now, ctx, stroke))
                        except own.LetGo:
                            raise Slid(stale.told(stale.LOOKS, n, len(call.plan)), why.CHANGED) from None
                    call.lent = step.do == "move" and bool(step.points) and hand is not None
            call.did(stroke)
            if ctx.cancelled():  # it was cut short (a held key), so it is not said to be done
                raise _Stopped
        if look is not None and isinstance(to := look.slid(pressed=True), tuple):
            _rest(ctx, time.monotonic() + SHOWN)
            if (hit := look.hit(to)) != stale.MINE:
                raise why.Failed(stale.told_slid(screen, look.at, to, hit), why.NOT_CONFIRMED)
        return note

    @staticmethod
    def _now(ctx: ToolContext, stroke: Step) -> None:
        from alice.modes import own
        from alice.tools.computer import _pyautogui

        if stroke.do == "move" and stroke.points:
            own.hovers(*stroke.points[-1])
        _send(ctx, _pyautogui(), stroke)  # ALICE's own mouse or the real one, as it is at this moment

    @staticmethod
    def _type(ctx: ToolContext, step: Step, call: Call) -> str:
        """In small pieces: between two of them she hears the user, and Stop or their own hand ends it. Before the first the
        right field has the keyboard, and after the last the text is in it, as far as Windows can tell (alice/tools/typed.py)."""
        from alice.modes import drive
        from alice.telemetry import request

        def pause(seconds: float) -> None:
            _rest(ctx, time.monotonic() + seconds)

        call.typed = ""
        into, wrong = typed.ready(call.clicked, partial(typing_field, call), typed.at_point, pause)
        if wrong:
            raise why.Failed(f"NOT TYPED: {wrong}. Nothing was sent. Click the field first, in the newest picture.", why.WRONG_FIELD)
        if into is not None and into.password:
            ctx.state[why.SECRET] = True
        # A live model made the same call twice, and the sentence went into the middle of itself (2026-12-27). Not in a round of many,
        # and not after a key: there it is meant
        held = typed.stood(into, step.text) if call.just_clicked and not call.again else []
        already = typed.stands(held, step.text)
        text = step.text[len(step.text.rstrip("\n")):] if already else step.text  # Enter is still pressed
        before = typed.before_caret(into, min(typed.BACK, len(text) + 20)) if into is not None and not already else None
        text = text.replace("\r\n", "\n")
        inner = len(text.rstrip("\n"))  # the line breaks at the very end are there to send it
        chat = "\n" in text[:inner] and in_a_chat()
        for at in range(0, len(text), CHUNK):
            try:
                if ctx.cancelled():
                    raise why.Failed("the user stopped ALICE", why.STOPPED)
                with drive.driving(ctx):
                    request.acted(ctx)
                    if chat:
                        type_out(text[at:at + CHUNK], max(0, inner - at))
                    else:
                        type_out(text[at:at + CHUNK])
            except ToolError as e:
                if at:
                    e.args = (f"{e} ({at} of {len(step.text)} characters were typed)",)
                raise
        if into is None:
            return ""
        if already:
            call.typed = typed.IN
            return typed.ALREADY if call.judge else f"{typed.LANDED} {typed.ALREADY}"
        call.typed = typed.landed(into, step.text, before, pause)
        if call.typed == typed.NOT_IN:
            raise why.Failed("NOT TYPED: the text was sent, but it is not in the field. If the newest picture shows it there, go on "
                             "without typing it again; if not, click the field and type it once more.", why.NOT_TYPED)
        if call.typed == typed.OTHER:
            return "the field shows something else than what you typed: it may have completed or changed it. Look before you go on."
        if call.typed != typed.IN:
            return ""
        more = "" if call.again else typed.beside(into, step.text, held)
        return more if call.judge else f"{typed.LANDED} {more}".rstrip()


TOOLS = [Hands()]
