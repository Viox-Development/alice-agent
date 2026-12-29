"""The `sketch` tool: a whole drawing in one call, in whatever app has a place to draw (#1740).

With `hands` a live model drew a picture as single drags between points of the whole screen, 0-1000 both ways. On a wide
screen a thousandth is more than twice as long across as down, so nothing kept its proportions; three points made a line, no
shape was closed, nothing was filled and what lies behind something was drawn through it. Here the model gives what it is
good at, the picture itself as an SVG, and this does the rest: the scale, the curves, the order, what is hidden, the colours
and the fills (alice/tools/penplan.py). It knows no subject and no app: the places of the pen, the bucket and the colours
come from the model, which sees them.

Every line and click goes out through alice/tools/hands.py, so the mode, the safety gate, Stop, double Esc and the user's own
hand hold for each of them. What the screen shows is checked on the way: a first line that leaves nothing, a bucket that runs
over, a colour that isn't where it was said to be.
"""

from __future__ import annotations

import logging
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.reflex.close_up import Region
from alice.tools import penplan
from alice.tools.base import COMPUTER, Tool, ToolContext, ToolError, ToolResult, obj
from alice.tools.hands import NOT_SEEN, Hands, Step, drives, pictured
from alice.tools.pace import WINDOWS, next_frame, paces
from alice.tools.penplan import Area, Line, Plan
from alice.tools.svg import BadSvg, Colour, Drawing, read

LOG = logging.getLogger(__name__)
GRIP = 0.012  # s the button is down before a line and after it, where nothing better than a clock tells when the app has looked
BATCH = 12  # lines between two looks at the canvas
NEW = 3  # as many after a colour was chosen: did the app take it?
HOVER, HOVER_LONG = 0.015, 0.08  # s on a colour or a tool before the click, in it and after it, and as long as it gets when the
# app didn't take it: some see only what the pointer has been over for a moment, and then the line comes in the old colour
HOVER_BUSY = 0.4  # s for an app that was still loading the pen: Paint then looks where the pointer is by the time it gets to
# the click, and 0.08 s later that is on the canvas, so the colour is never chosen
THERE = 0.93  # of each line's own pixels must have ink: less, and corners are missing
MAX_SECONDS = 100.0  # of one drawing: after that the model looks
APPEARS = 0.9  # s at most for the first line to be seen
FILLS = 0.5  # s at most for a filled area to be seen
BEHIND = 3.0  # s at most until an app has drawn what it got, as long as there is more to be seen each time
PEN = 3.0  # px: how broad a line is until the first one has been measured
INK = 36  # 0-255: a pixel that changed this much has something on it
SAME = 40  # 0-255: the same colour, as far as anybody can see
LIKE = 84  # 0-255: near enough that the app's own colour stands for the one the drawing names
NEAR = 44  # px round the place given for a colour in which it is looked for
ROOM = 0.03  # of the canvas on each side that stays free
UNDO_MORE = 6  # presses beyond the number of lines, for an app that counts otherwise
NOW: Colour = (-1, -1, -1)  # the colour that is chosen in the app, whatever it is
BLACK: Colour = (0, 0, 0)
LEARNED: dict[int, int] = {}  # window -> which of the paces it kept up with the last time


@dataclass
class Tools:
    """Where the app has its things, in pixels."""

    pen: tuple[int, int] | None = None
    bucket: tuple[int, int] | None = None
    colours: dict[Colour, tuple[int, int]] = field(default_factory=dict)


def far(a: Colour, b: Colour) -> float:
    return max(abs(x - y) for x, y in zip(a, b))


def _apart(a: Colour, b: Colour) -> float:
    """How different two colours look: green counts most, blue least."""
    return (2 * (a[0] - b[0]) ** 2 + 4 * (a[1] - b[1]) ** 2 + 3 * (b[2] - a[2]) ** 2) ** 0.5 / 3


# ------------------------------------------------------------------ what the model gave
def _numbers(value: Any) -> list[float]:
    if isinstance(value, dict):
        value = value.get("at") or value.get("point") or value.get("box") or []
    if isinstance(value, str):
        value = re.findall(r"-?\d+(?:\.\d+)?", value)
    while isinstance(value, (list, tuple)) and value and isinstance(value[0], (list, tuple)):
        value = [v for row in value for v in row]
    try:
        return [float(v) for v in value or []]
    except (TypeError, ValueError):
        return []


def _spot(screen: Region, value: Any, what: str) -> tuple[int, int]:
    p = _numbers(value)
    if len(p) == 4:  # a box, as vision models give the place of a thing
        p = [(p[0] + p[2]) / 2, (p[1] + p[3]) / 2]
    if len(p) != 2 or not all(0 <= v <= 1000 for v in p):
        raise ToolError(f"{what}: give its place as [y, x], each 0-1000 of the newest picture, y first")
    return screen.point(p[0], p[1])


def _rgb(value: Any) -> Colour | None:
    from PIL import ImageColor

    try:
        rgb = ImageColor.getrgb(str(value).strip())
    except ValueError:
        return None
    return rgb[0], rgb[1], rgb[2]


def _tool(ctx: ToolContext, screen: Region, value: Any, what: str) -> tuple[int, int] | None:
    """The place of the pen or the bucket. With its name the click goes on the thing of that name, as `reflex` does it: two
    tools stand side by side and are a few pixels each in the picture."""
    from alice.tools import pointed

    if value in (None, "", [], {}):
        return None
    x, y = _spot(screen, value, what)
    name = str(value.get("name") or "").strip() if isinstance(value, dict) else ""
    if name:
        edges = (screen.left, screen.top, screen.left + screen.width, screen.top + screen.height)
        try:
            x, y, _here, _known = pointed.settle_on(f'"{name}"', x, y, screen.holds, edges, ctx.state.get("shown_names") or ())
        except pointed.Ask as e:  # another tool is there: a look at it, as for a click, and nothing is drawn with the wrong one
            told = pointed._ask(ctx, screen, x, y, *e.args, goal=name)
            raise ToolError(f"{what}: {told.text}") from None
    return x, y


def swatch(screen: Region, x: int, y: int, colour: Colour) -> tuple[int, int]:
    """The place of a colour in the app. A colour shows itself, so the click goes to the middle of the nearest patch that has
    it. ToolError when there is nothing like it: a wrong colour would be all over the picture."""
    from alice.reflex.close_up import capture

    left, top = max(screen.left, x - NEAR), max(screen.top, y - NEAR)
    right, bottom = min(screen.left + screen.width, x + NEAR), min(screen.top + screen.height, y + NEAR)
    img = capture(Region(left, top, right - left, bottom - top)).convert("RGB")
    px = img.load()
    w, h = img.size
    best: tuple[float, int, int, Colour] | None = None
    for j in range(2, h - 2, 2):
        for i in range(2, w - 2, 2):
            here = px[i, j]
            if any(far(here, px[i + dx, j + dy]) > 12 for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2))):
                continue  # an edge
            off = _apart(here, colour) + 1.2 * ((i + left - x) ** 2 + (j + top - y) ** 2) ** 0.5
            if best is None or off < best[0]:
                best = (off, i, j, here)
    if best is None or _apart(best[3], colour) > LIKE:
        there = px[min(w - 1, max(0, x - left)), min(h - 1, max(0, y - top))]
        raise ToolError(f"NOT DONE: the colour #{'%02x%02x%02x' % colour} is not at the place you gave; there is "
                        f"#{'%02x%02x%02x' % there}. Nothing was drawn. Look at the colours the app shows, closer if they are small, and give "
                        "their places again.")
    _off, i, j, here = best

    def reach(dx: int, dy: int) -> int:
        n = 0
        while 0 <= i + (n + 1) * dx < w and 0 <= j + (n + 1) * dy < h and far(here, px[i + (n + 1) * dx, j + (n + 1) * dy]) <= 12 and n < 14:
            n += 1
        return n
    return left + i + (reach(1, 0) - reach(-1, 0)) // 2, top + j + (reach(0, 1) - reach(0, -1)) // 2


def canvas(shot: Any) -> tuple[tuple[int, int, int, int], Colour]:
    """The part of the box that is really paper, and its colour. A model's box is some pixels off, and a line that begins on
    the frame of the canvas draws nothing or moves something."""
    small = shot.convert("RGB").quantize(64).convert("RGB")
    colours = small.getcolors(shot.width * shot.height) or [(1, (255, 255, 255))]
    most = max(colours)[1]
    w, h = shot.size
    px = shot.load()
    mid = [px[x, y] for x in range(w // 4, 3 * w // 4, max(1, w // 40)) for y in range(h // 4, 3 * h // 4, max(1, h // 40))]
    paper = max(((sum(far(c, p) <= 12 for p in mid), c) for c in {most, *mid[::17]}), key=lambda t: t[0])[1]

    def bare(line: list[Any]) -> bool:
        return sum(far(c, paper) <= 24 for c in line) * 2 >= len(line)

    def trim(count: int, line: Callable[[int], list[Any]], back: bool) -> int:
        for n in range(count // 6):
            if bare(line(count - 1 - n if back else n)):
                return n
        return 0  # it isn't the frame: a picture that is there already

    def row(y: int) -> list[Any]:
        return [px[x, y] for x in range(w // 10, 9 * w // 10, 3)]

    def col(x: int) -> list[Any]:
        return [px[x, y] for y in range(h // 10, 9 * h // 10, 3)]
    left, right, top, bottom = trim(w, col, False), trim(w, col, True), trim(h, row, False), trim(h, row, True)
    return (left, top, w - right, h - bottom), (paper[0], paper[1], paper[2])


# ------------------------------------------------------------------ the tool
FIX = ("Look at the picture that comes with this as somebody who doesn't know what it should be: would they say what it is? Are the parts "
       "where they belong and in the right size against each other, is something missing? If something is wrong, put it right once: only new "
       "things on top = sketch again with the same box and viewBox and just those shapes; a part that is wrong = sketch with the whole drawing "
       "again and instead = true, which takes this one back first. If it is good, say in one short sentence that it is done.")


class Sketch(Tool):
    name = "sketch"
    description = (
        "Draw or write by hand into the document that is open, in any app or page where a mouse can draw: a picture, a sign, a diagram, "
        "letters. You give the whole drawing as one SVG; the tool draws it there with the mouse, with smooth curves and the right "
        "proportions, hides what lies behind something else, chooses the colours and fills the areas.\n"
        "- First make the app ready: an empty canvas, a pen or brush to be had, no menu open. The tool chooses the pen, the bucket and "
        "the colours itself when you give their places.\n"
        "- Places are 0-1000 of the newest whole picture of the screen, top first.\n"
        "- The answer comes with a picture of the result."
    )
    parameters = obj({
        "svg": {"type": "string", "description":
                "The drawing: <svg viewBox=\"0 0 W H\"> with path, circle, ellipse, rect, line, polyline, polygon, text, and g with "
                "transform. W and H as the thing itself needs them; it is fitted into the box and never stretched. Later shapes lie over "
                "earlier ones and hide them, so begin with what is furthest back. A body is ONE closed outline with a fill: a path with "
                "curves (C, Q, A) that has the turns its real outline has. It gets a border in its stroke, without one in its own colour. "
                "Bars, tubes and wires are lines with a stroke-width (in units of the viewBox) and fill=\"none\"; without stroke-width a "
                "line is as broad as the app's pen. text is written with the pen in single lines, any language, one line each; "
                "font-family=\"cursive\" for handwriting. No gradients, no filters, no markers. Usually 8 to 40 shapes, a diagram may have more."},
        "box": {"type": "array", "items": {"type": "number"}, "description":
                "[top, left, bottom, right] of the empty part of the canvas it goes on, inside its edges."},
        "colours": {"type": "array", "description": "The colours the app shows that the drawing needs, with their places, white too when something white lies "
                    "on something coloured; each one in the SVG becomes the most similar of these. Without them all is drawn in the colour that is chosen now.",
                    "items": {"type": "object", "properties": {
                        "colour": {"type": "string", "description": "#rrggbb as it looks there"},
                        "at": {"type": "array", "items": {"type": "number"}, "description": "Its place: [y, x]"}}, "required": ["colour", "at"]}},
        "pen": {"type": "object", "description": "The app's pen or brush, always when you give a bucket.", "properties": {
            "at": {"type": "array", "items": {"type": "number"}, "description": "Its place: [y, x]"},
            "name": {"type": "string", "description": "What it is called in the app, if you know"}}, "required": ["at"]},
        "bucket": {"type": "object", "description": "The app's tool that fills an area, if it has one. Without it areas are hatched with the pen.",
                   "properties": {"at": {"type": "array", "items": {"type": "number"}, "description": "Its place: [y, x]"},
                                  "name": {"type": "string", "description": "What it is called in the app, if you know"}}, "required": ["at"]},
        "instead": {"type": "boolean", "description": "Take your last drawing back first (undo), then draw this one."},
    }, ["svg", "box"])
    risk = COMPUTER

    def summary(self, args: dict[str, Any]) -> str:
        return f"{len(re.findall(r'<(?:path|circle|ellipse|rect|line|poly|text)', str(args.get('svg') or '')))} shapes"

    def run(self, ctx: ToolContext, svg: str = "", box: Any = None, colours: Any = None, pen: Any = None, bucket: Any = None,
            instead: bool = False) -> ToolResult:
        from alice.modes import dry_run, step_confirm
        from alice.modes.policy import guard

        guard(ctx, self.name, "draw")
        try:
            drawing = read(str(svg or ""))
        except BadSvg as e:
            raise ToolError(f"svg: {e}") from None
        b = _numbers(box)
        if len(b) != 4 or not all(0 <= v <= 1000 for v in b) or b[2] - b[0] < 10 or b[3] - b[1] < 10:
            raise ToolError("box is [top, left, bottom, right] of the free part of the canvas, each 0-1000 of the newest picture")
        screen, monitor = pictured(ctx)
        (x0, y0), (x1, y1) = screen.point(b[0], b[1]), screen.point(b[2], b[3])
        whole = Region(x0, y0, x1 - x0, y1 - y0)
        skipped = dry_run.intercept(ctx, self.name, "draw", target=f"a drawing of {len(drawing.shapes)} shapes",
                                    point=(x0 + whole.width // 2, y0 + whole.height // 2))
        if skipped is not None:
            return ToolResult(skipped)
        with step_confirm.allowed():  # the drawing is one step, not each of its lines
            return Artist(ctx, screen, monitor, whole).draw(drawing, colours, pen, bucket, bool(instead))


def front(ctx: ToolContext) -> int | str:
    """The window that gets the keys: its handle on Windows, elsewhere the program it belongs to (there is no handle, and a
    title changes as one draws). 0: not known, or ALICE's own keyboard presses them, which knows its window itself."""
    from alice.modes import own

    if own.hand_for(ctx) is not None:
        return 0
    if sys.platform != "win32":
        from alice.safety import privacy

        win = privacy.foreground_window()
        return win.process if win is not None else 0
    from alice.tools import screens

    found = screens.Desk().front()
    return found.handle if found is not None else 0


class Artist:
    """One drawing on its way."""

    def __init__(self, ctx: ToolContext, screen: Region, monitor: int, whole: Region):
        self.ctx, self.screen, self.monitor, self.whole = ctx, screen, monitor, whole
        self.hands = Hands()
        self.tools = Tools()
        self.paper: Colour = (255, 255, 255)
        self.rect = whole
        self.pen = PEN
        self.paces, self.at, self.missed = paces(), 0, 0  # which of them, and how many batches it lost corners in
        self.frames = self.paces is WINDOWS
        self.hover = 0.0 if self.frames else HOVER
        self.exact, self.share = True, 0.0  # is it the pace that decides how much of a line can be seen? How much was it?
        self.again_for = {"shape": 0, "colour": 0}  # lines that were drawn once more, and why
        self.lines = self.filled = 0
        self.notes: list[str] = []
        self.began = time.monotonic()
        self.chosen: Colour | None = None
        self.holding = ""  # "pen" | "bucket"
        self.before: Any = None
        self.drawn_in: int | str = 0  # the one that was drawn in

    # -------------------------------------------------------------- input
    def send(self, *steps: Step) -> None:
        res = self.hands._run(self.ctx, list(steps), self.screen, self.monitor, judge=False,
                              looked=bool(self.lines or self.holding))  # it finds the canvas and the colours itself, and looks at each line
        if not res.text.startswith("done:"):
            raise ToolError(res.text)

    def click(self, at: tuple[int, int]) -> None:
        self.send(Step("click", [at], said=1))

    def press(self, at: tuple[int, int]) -> None:
        """A button or a colour of the app."""
        if drives(self.ctx):
            self.send(Step("move", [at], said=1))
            self.beat()
        self.send(Step("click", [at], said=1, seconds=max(GRIP, self.hover)))
        self.beat()

    def beat(self) -> None:
        """Until the app has seen where the pointer is."""
        self.wait(self.hover)
        if self.frames:
            next_frame()

    def undo_key(self) -> None:
        """Ctrl+Z, only into the window that was drawn in: with another app in front it took back the user's own work there."""
        now = front(self.ctx) if self.drawn_in else 0
        # Off Windows the system doesn't always say what is in front (a Wayland compositor): that is no other window
        if self.drawn_in and now != self.drawn_in and (now or sys.platform == "win32"):
            raise ToolError("STOPPED: another window came to the front, so Ctrl+Z was not pressed: it would undo something there. Bring the drawing "
                            "app to the front, look at the canvas, then go on.")
        self.send(Step("key", keys=["ctrl+z"]))

    def undo(self, times: int, before: Any) -> bool:
        """Is the canvas as it was before? An app that draws everything anew draws the edges a little differently."""
        rest = max(40, self.changed(before, self.shot()).histogram()[255] // 8)
        for _n in range(times):
            self.undo_key()
            self.wait(0.02)
        end = time.monotonic() + FILLS
        while self.changed(before, self.shot()).histogram()[255] >= rest:
            if time.monotonic() > end:
                return False
            self.wait(0.04)
        return True

    def take(self, what: str) -> None:
        at = self.tools.pen if what == "pen" else self.tools.bucket
        if self.holding != what and at is not None:
            self.press(at)
        self.holding = what

    def again(self, colour: Colour) -> None:
        self.chosen, self.hover = None, min(HOVER_LONG, max(0.01, 2.2 * self.hover))
        self.choose(colour)

    def choose(self, colour: Colour) -> None:
        at = self.tools.colours.get(colour)
        if self.chosen != colour and at is not None:
            self.press(at)
        self.chosen = colour

    def step(self, line: Line) -> Step:
        r = self.rect
        pts = [(min(r.left + r.width - 1, max(r.left, round(r.left + x))), min(r.top + r.height - 1, max(r.top, round(r.top + y))))
               for x, y in line.points]
        if len(pts) < 2 or pts[0] == pts[-1] and len(pts) == 2:  # a dot: a press that doesn't move is not taken for one everywhere
            pts = [pts[0], (pts[0][0] + 1, pts[0][1])]
        if len(pts) == 2:  # two points are something that is moved (hands.py), more are a line
            pts.insert(1, ((pts[0][0] + pts[1][0]) // 2, (pts[0][1] + pts[1][1]) // 2))
        hold = 0.0 if self.frames else GRIP
        return Step("drag", pts, said=len(pts), grip=hold, press=hold, corners=self.paces[self.at])

    def late(self) -> bool:
        return time.monotonic() - self.began > MAX_SECONDS

    def trace(self, lines: list[Line]) -> bool:
        """All of them, one colour after another. False: the time was over first."""
        for colour, some in penplan.by_colour(lines):
            self.take("pen")
            self.choose(colour)
            at, many = 0, NEW
            while at < len(some):
                if self.late():
                    return False
                self.put(some[at:at + many], colour)
                at, many = at + many, BATCH
        return True

    def slower(self) -> bool:
        """The next pace. False: there is none, or it isn't the pace."""
        if not self.exact or self.at + 1 >= len(self.paces):
            return False
        self.at += 1
        return True

    def put(self, some: list[Line], colour: Colour) -> None:
        """Some lines, and once more when the canvas shows that the app didn't get all of it: more slowly, or in the right colour."""
        first, pace = 0.0, self.at
        for turn in range(6):
            before = self.shot()
            try:
                self.send(*(self.step(ln) for ln in some))
            except ToolError as e:  # "3 of 12 steps were done": they are on the canvas and can be taken back
                done = re.search(r"\((\d+) of \d+ steps?", str(e))
                self.lines += int(done[1]) if done else 0
                raise
            self.lines += len(some)
            wrong = self.wrong(before, some, colour)
            if wrong == "shape" and first and self.paces[self.at].sure and self.share < first + 0.05:  # a chalk or a spray has gaps at any pace
                self.exact, self.at, pace = False, min(1, len(self.paces) - 1), len(self.paces)
            if not wrong or turn == 5 or self.late() or (wrong == "shape" and not self.slower()):
                break
            if wrong == "shape":
                first = first or self.share
            if not self.undo(len(some), before):
                self.notes.append("Some lines are not quite right, and undo did not take them back.")
                break
            self.lines -= len(some)
            self.again_for[wrong] += len(some)
            if wrong == "colour":
                self.again(colour)
        if self.at > pace:  # a computer that was busy for a moment is no slow app: only the second time it stays slower
            self.missed += 1
            if self.missed < 2:
                self.at = pace

    def wrong(self, before: Any, some: list[Line], colour: Colour) -> str:
        """What the canvas shows of these lines: "" = as they should be, "colour", "shape"."""
        from PIL import Image, ImageChops, ImageStat

        mine = self.band(some, 1)
        want = self.real.get(colour, colour)
        size = max(1, mine.histogram()[255])
        now = time.monotonic()
        end, last_end, share, still = now + FILLS, now + BEHIND, 0.0, 0
        while True:
            self.wait(0.03)
            shot = self.shot()
            marks = self.changed(before, shot, 24)
            if colour != NOW:  # over something that has this colour already nothing changes
                marks = ImageChops.lighter(marks, ImageChops.invert(self.changed(shot, Image.new("RGB", shot.size, want), SAME)))
            last, share = share, ImageChops.darker(mine, marks).histogram()[255] / size
            if share >= THERE:  # each one, not only all together
                share = min([share, *(self.seen(ln, marks) for ln in some if ln.length() > 25)])
            if share > last:  # it is still at it
                end = min(last_end, time.monotonic() + FILLS)
            still = still + 1 if share and share == last else 0
            if share >= THERE or still >= 2 or time.monotonic() > end:
                break
        if colour != NOW:
            r, g, b = ImageChops.difference(before, shot).split()
            ink = ImageChops.darker(ImageChops.lighter(ImageChops.lighter(r, g), b), mine)
            most = next((v for v in range(255, 0, -1) if sum(ink.histogram()[v:]) >= 5), 0)
            if most > INK:  # a soft pen is paler at its sides
                full = ink.point([255 if v >= 0.8 * most else 0 for v in range(256)])
                mean = ImageStat.Stat(shot, full).mean
                if _apart((round(mean[0]), round(mean[1]), round(mean[2])), want) > LIKE:
                    return "colour"
        self.share = share
        return "" if share >= THERE or not self.exact else "shape"

    @staticmethod
    def seen(line: Line, marks: Any) -> float:
        """How much of a line has ink."""
        from PIL import Image, ImageChops, ImageDraw

        xs, ys = zip(*((round(x), round(y)) for x, y in line.points))
        box = (min(xs), min(ys), max(xs) + 1, max(ys) + 1)
        mine = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        ImageDraw.Draw(mine).line([(x - box[0], y - box[1]) for x, y in zip(xs, ys)], fill=255)
        return ImageChops.darker(mine, marks.crop(box)).histogram()[255] / max(1, mine.histogram()[255])

    # -------------------------------------------------------------- eyes
    def shot(self) -> Any:
        from alice.reflex.close_up import capture

        return capture(self.rect).convert("RGB")

    def wait(self, seconds: float) -> None:
        from alice.tools.hands import _rest, _Stopped

        try:
            _rest(self.ctx, time.monotonic() + seconds)
        except _Stopped:
            raise ToolError("the user stopped ALICE") from None

    @staticmethod
    def changed(a: Any, b: Any, least: int = INK) -> Any:
        """255 where the two pictures differ."""
        from PIL import ImageChops

        r, g, bl = ImageChops.difference(a, b).split()
        return ImageChops.lighter(ImageChops.lighter(r, g), bl).point([255 if v >= least else 0 for v in range(256)])

    def band(self, lines: list[Line], width: float) -> Any:
        from PIL import Image, ImageDraw

        out = Image.new("L", (self.rect.width, self.rect.height), 0)
        d = ImageDraw.Draw(out)
        for ln in lines:
            d.line([(round(x), round(y)) for x, y in ln.points], fill=255, width=max(1, round(width)), joint="curve")
            for x, y in (ln.points[0], ln.points[-1]):
                d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=255)
        return out

    def try_out(self, line: Line) -> None:
        """The first line shows whether a pen is chosen, whether this is a canvas, and how broad the pen is. Nothing else is
        drawn before that is known."""
        from PIL import ImageChops

        before = self.shot()
        self.take("pen")
        self.choose(line.colour)
        self.lines += 1
        near, waited = self.band([line], 40), False
        sure, hover = self.paces[self.at].sure, self.hover
        size, long = self.rect.width * self.rect.height, max(line.length(), 1.0)
        for turn in range(3):
            self.send(self.step(line))
            end, ink, beside, last = time.monotonic() + (APPEARS if sure or turn else APPEARS / 2), 0, 0, -1
            while True:
                self.wait(0.05)
                marks = self.changed(before, self.shot())
                ink, all_ = ImageChops.darker(marks, near).histogram()[255], marks.histogram()[255]
                beside = all_ - ink
                if turn and all_ < 5 and not waited and time.monotonic() > end:  # not one pixel: a page that was just opened can stand still
                    waited, end = True, end + BEHIND
                if ink >= 0.4 * long and all_ == last or time.monotonic() > end:
                    break
                last = all_
            if turn == 2 or turn and all_ >= 5 or ink >= 0.4 * long or beside > 0.03 * size:
                break
            if all_ >= 5:  # only its two ends: it went too fast for this app
                if sure or not self.undo(1, before):
                    break
            elif (sure or turn) and self.tools.pen is None:  # without a place for the pen it may be a rubber
                break
            else:
                # Nothing at all: it went too fast, or a click on the pen or the colour was lost, and white on white can't be seen. Once
                # more, slowly. No undo: if the app took no line, that would take back something of the user's
                self.holding, self.chosen = "", None
                self.hover = HOVER_BUSY if turn else HOVER_LONG
                self.take("pen")
                self.choose(line.colour)
                self.hover = HOVER_LONG if sure or turn else hover
            if not sure:
                self.at = next((n for n, p in enumerate(self.paces) if p.sure), len(self.paces) - 1)
        if beside > max(0.03 * size, 3 * ink):
            self.undo_key()
            raise ToolError("NOT DONE: the first line changed a large part of the canvas, so what is chosen in the app is not a pen but "
                            "something that fills, moves or selects. It was undone and nothing else was drawn. Choose the pen or brush, then call sketch again.")
        if ink < 0.4 * long:
            raise ToolError(f"NOT DONE, {NOT_SEEN}: the first line left " + ("only a few dots" if ink else "nothing") + " on the canvas, so nothing "
                            "else was drawn. Look at the picture: is a pen or brush chosen (not a rubber, a selection or a text tool), is its colour "
                            "different from the paper, is the box on the canvas, is a menu open? Put it right, then call sketch again.")
        if (wrong := self.wrong(before, [line], line.colour)) and self.undo(1, before):
            self.lines -= 1
            self.again_for[wrong] += 1
            if wrong == "colour":
                self.again(line.colour)
            else:
                self.slower()
                self.choose(line.colour)
            self.missed = 1  # one line, and nothing else going on: what it needs holds for the others
            self.put([line], line.colour)
            self.missed = 0
        marks = ImageChops.darker(self.changed(before, self.shot(), 90), near)  # only now all of it is there
        self.pen = min(30.0, max(1.0, marks.histogram()[255] / long))

    # -------------------------------------------------------------- the bucket
    def fill(self, plan: Plan) -> list[tuple[Any, Colour]]:
        """Fill the areas; the masks of those that have to be done with the pen come back."""
        from PIL import Image, ImageChops

        left: list[tuple[Any, Colour]] = []
        todo = plan.areas
        refused = 0
        lines = self.band(plan.first, self.pen + 4)
        for turn in (1, 2):
            shot = self.shot()
            for colour in dict.fromkeys(a.colour for a in todo):
                n = plan.colours.index(colour) + 1
                its = plan.wanted.point([255 if i == n else 0 for i in range(256)])
                may = ImageChops.lighter(its, lines)  # `lines` are broad enough for its border
                for area in [a for a in todo if a.colour == colour]:
                    if self.late() or refused > 2:
                        return left
                    x, y = area.at
                    if far(shot.getpixel((x, y)), self.look(colour)) <= SAME:
                        continue  # it came with another one
                    self.take("bucket")
                    self.choose(colour)
                    self.click((self.rect.left + x, self.rect.top + y))
                    was, end = shot, time.monotonic() + FILLS
                    while True:
                        self.wait(0.02)
                        shot = self.shot()
                        if far(shot.getpixel((x, y)), was.getpixel((x, y))) > 8 or time.monotonic() > end:
                            break
                    for again in range(6):  # the app has not taken the colour yet: as `put`, until it has or the pointer rested as long as it gets
                        if far(shot.getpixel((x, y)), was.getpixel((x, y))) <= 8 or _apart(shot.getpixel((x, y)), self.look(colour)) <= LIKE \
                                or again and self.hover >= HOVER_LONG or not self.undo(1, was):
                            break
                        self.again(colour)
                        self.click((self.rect.left + x, self.rect.top + y))
                        self.wait(0.15)
                        shot = self.shot()
                    marks = self.changed(was, shot, 12)
                    done = marks.histogram()[255]
                    over = done - ImageChops.darker(marks, may).histogram()[255]
                    if over > max(300, 0.3 * area.size):  # through a gap, all over the paper
                        self.undo(1, was)
                        shot = self.shot()
                        left.append((self.part(plan, area), colour))
                    elif not done:
                        refused += 1
                        if refused > 2 and not self.filled:
                            self.notes.append("The bucket filled nothing: it is not at the place you gave. The areas are empty.")
                            return left
                    else:
                        self.filled += 1
            if turn == 2:
                break
            # What is still empty: something that was on the canvas already, or an edge nobody could foresee, cuts it in two
            self.wait(0.1)
            shot, todo = self.shot(), []
            for n, colour in enumerate(plan.colours, 1):
                if not any(a.colour == colour for a in plan.areas):
                    continue
                empty = ImageChops.invert(self.changed(shot, Image.new("RGB", shot.size, self.paper), 13))
                its = plan.wanted.point([255 if i == n else 0 for i in range(256)])
                for m, _c in left:
                    its = ImageChops.subtract(its, m)
                todo += [a for a, _p in penplan.areas(ImageChops.subtract(ImageChops.darker(its, empty), lines), colour) if a.deep >= 3 and a.size > 60]
            todo = sorted(todo, key=lambda a: -a.size)[:16]
        return left

    def look(self, colour: Colour) -> Colour:
        """A colour of the app as it really is."""
        return self.real.get(colour, colour)

    def part(self, plan: Plan, area: Area) -> Any:
        from PIL import ImageChops

        n = plan.colours.index(area.colour) + 1
        its = plan.wanted.point([255 if i == n else 0 for i in range(256)])
        mask = ImageChops.subtract(its, self.band(plan.first, self.pen + 1))
        for a, part in penplan.areas(mask, area.colour):
            if a.at == area.at:
                return penplan.painted(part, mask.size)
        return mask

    # -------------------------------------------------------------- the whole
    def prepare(self, drawing: Drawing, colours: Any, pen: Any, bucket: Any) -> tuple[Callable[[Colour], Colour], Callable[[Colour], Colour | None]]:
        from alice.reflex.close_up import capture

        shot = capture(self.whole).convert("RGB")
        (left, top, right, bottom), self.paper = canvas(shot)
        room = max(6, round(ROOM * min(right - left, bottom - top)))
        self.rect = Region(self.whole.left + left + room, self.whole.top + top + room, right - left - 2 * room, bottom - top - 2 * room)
        if self.rect.width < 40 or self.rect.height < 40:
            raise ToolError("the box is too small to draw in; give the whole free part of the canvas, or make the window larger")
        self.tools.pen = _tool(self.ctx, self.screen, pen, "pen")
        self.tools.bucket = _tool(self.ctx, self.screen, bucket, "bucket")
        self.real: dict[Colour, Colour] = {}
        for row in colours if isinstance(colours, list) else []:
            colour = _rgb((row.get("colour") or row.get("color")) if isinstance(row, dict) else None)
            if colour is None:
                raise ToolError("colours: each one is {\"colour\": \"#rrggbb\", \"at\": [y, x]}")
            self.tools.colours[colour] = _spot(self.screen, row.get("at"), f"the colour {row.get('colour')}")
        have = list(self.tools.colours)
        if any(self.rect.holds(*at) for at in self.tools.colours.values()):
            raise ToolError("the box goes over the colours of the app; give only the free part of the canvas")
        paper = self.paper
        if not have:
            self.real[NOW] = BLACK
            return (lambda c: paper if _apart(c, paper) < 30 else NOW), \
                   (lambda c: paper if _apart(c, paper) < 30 else NOW if sum(c) < 200 else None)

        def line_colour(c: Colour) -> Colour:
            best = min(have, key=lambda h: _apart(h, c))
            return paper if _apart(paper, c) < min(30.0, _apart(best, c) + 1) else self.find(best)

        def fill_colour(c: Colour) -> Colour | None:
            best = min(have, key=lambda h: _apart(h, c))
            if _apart(paper, c) <= _apart(best, c):
                return paper if _apart(paper, c) < LIKE else None
            return self.find(best) if _apart(best, c) < 1.3 * LIKE else None
        return line_colour, fill_colour

    def find(self, colour: Colour) -> Colour:
        """Make sure of a colour the drawing needs, before the first line."""
        from alice.reflex.close_up import capture

        if colour not in self.real:
            try:
                x, y = self.tools.colours[colour] = swatch(self.screen, *self.tools.colours[colour], colour)
            except ToolError as e:
                wrong = []  # one look at the app is enough for all of them
                for c, at in self.tools.colours.items():
                    try:
                        swatch(self.screen, *at, c)
                    except ToolError:
                        wrong.append(f"#{'%02x%02x%02x' % c}")
                if len(wrong) > 1:
                    e.args = (f"{e} The same goes for {', '.join(w for w in wrong if w != '#%02x%02x%02x' % colour)}.",)
                raise
            seen = capture(Region(x - 1, y - 1, 3, 3)).convert("RGB").getpixel((1, 1))
            self.real[colour] = (seen[0], seen[1], seen[2])
        return colour

    def draw(self, drawing: Drawing, colours: Any, pen: Any, bucket: Any, instead: bool) -> ToolResult:
        from alice.tools.lettering import write

        line_colour, fill_colour = self.prepare(drawing, colours, pen, bucket)
        if instead:
            self.take_back()
        self.before, self.drawn_in = self.shot(), front(self.ctx)

        def plan_for(width: float) -> Plan:
            return penplan.make(drawing, self.rect.width, self.rect.height, width, self.paper, self.tools.bucket is not None,
                                line_colour, fill_colour, write)

        plan = plan_for(self.pen)
        for_paper = self.paper not in self.tools.colours  # nothing to paint white with
        lines = [ln for ln in plan.first or plan.last or plan.shades if ln.colour != self.paper or not for_paper]
        if not lines:
            raise ToolError("NOT DONE: nothing of this drawing would be seen, as all of it has the colour of the paper. Give the colours.")
        # The one with the most corners tells whether the app gets them all
        probe = max(lines[:40], key=lambda ln: (min(ln.length(), 80.0), len(ln.points)))
        self.ctx.state["sketch"] = self
        window = self.window()
        self.at = min(LEARNED.get(window, 0), len(self.paces) - 1)
        whole, why = False, None
        try:
            self.try_out(probe)
            if window and self.exact:
                LEARNED[window] = self.at
            if abs(self.pen - PEN) > 0.8:
                plan = plan_for(self.pen)
            rest = [ln for ln in plan.first if ln.points != probe.points or ln.colour != probe.colour]
            shades, last = ([ln for ln in some if (ln.points != probe.points or ln.colour != probe.colour) and not (for_paper and ln.colour == self.paper)]
                            for some in (plan.shades, plan.last))
            whole = self.trace(rest)
            if whole and plan.areas:
                for mask, colour in self.fill(plan):
                    shades = [Line(penplan.neat(w), colour) for w in penplan.shade(mask, self.pen, max(penplan.COVER * self.pen, mask.histogram()[255] / 9000))] + shades
            if self.holding == "bucket" and self.tools.pen is None and (shades or last):
                self.notes.append("What goes on top of the filled areas was left out, as you gave no place for the pen.")
            elif whole:
                whole = self.trace(shades) and self.trace(last)
            if self.tools.bucket is not None and self.tools.pen is not None:
                self.take("pen")  # as it was: the next line is one again
        except ToolError as e:
            if self.lines + self.filled > 1:
                e.args = (f"{e}\n(the drawing is not finished: {self.lines} lines are on the canvas)",)
            raise
        return self.tell(plan, whole, why)

    def window(self) -> int:
        """The one that is drawn in, 0 = not known."""
        from alice.modes import drive

        found = drive._window_at((self.rect.left + self.rect.width // 2, self.rect.top + self.rect.height // 2))
        return found[0] if found else 0

    def take_back(self) -> None:
        """Undo the last drawing, until the canvas is as it was before it."""
        old = self.ctx.state.get("sketch")
        if not isinstance(old, Artist) or old.before is None:
            return
        self.ctx.state["sketch"] = None
        left, self.drawn_in = old.lines + old.filled, old.drawn_in
        while left > -UNDO_MORE:
            if self.changed(old.before, old.shot()).histogram()[255] < 40:
                return
            for _n in range(max(1, left - 4)):  # the last ones one by one: some apps count otherwise
                self.undo_key()
                left -= 1
            self.wait(0.03)
        if not old.undo(0, old.before):
            raise ToolError("NOT DONE: undo did not take the last drawing away completely, so the new one was not begun. Look at the picture, make "
                            "the canvas empty in the way this app has for it, then call sketch without instead.")

    def tell(self, plan: Plan, whole: bool, _why: Any) -> ToolResult:
        import base64
        import io

        from PIL import ImageChops

        from alice.reflex.close_up import capture

        self.wait(0.12)
        shot = self.shot()
        lines = self.band([ln for ln in plan.first + plan.shades + plan.last if ln.colour != self.paper], 1)
        there = self.changed(self.before, shot, 24)
        share = ImageChops.darker(lines, there).histogram()[255] / max(1, lines.histogram()[255])
        seconds = time.monotonic() - self.began
        LOG.info("sketch: %d lines, %d areas, %.1f s, %s, drawn again: %s", self.lines, self.filled, seconds, self.paces[self.at], self.again_for)
        text = [f"done: drew {self.lines} lines" + (f" and filled {self.filled} areas" if self.filled else "") + f" in {seconds:.0f} s"]
        if not whole:
            text.append(f"NOT DONE: it is not finished, as {MAX_SECONDS:.0f} s were over. Draw the rest with fewer or simpler shapes.")
        if share < 0.8:
            text.append(f"{NOT_SEEN}: only {share:.0%} of its lines can be seen on the canvas. Something was in the way, or the box is not all canvas.")
        for colour, (x, y) in plan.missing[:6]:
            p = (self.rect.top + y - self.screen.top) / self.screen.height * 1000, (self.rect.left + x - self.screen.left) / self.screen.width * 1000
            self.notes.append(f"Not filled, as none of the colours you gave is like #{'%02x%02x%02x' % colour}: the area at [{p[0]:.0f}, {p[1]:.0f}].")
        text += [*self.notes, "RESULT: " + FIX]
        around = Region(self.whole.left, self.whole.top, self.whole.width, self.whole.height)
        img = capture(around).convert("RGB")
        img.thumbnail((1280, 1280))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        jpeg = base64.b64encode(buf.getvalue()).decode()
        eyes = self.ctx.state.get("close_looks")
        if isinstance(eyes, list):  # a live model gets it with this result (voice/one_model.py)
            eyes.append(jpeg)
            return ToolResult("\n".join(text))
        return ToolResult("\n".join(text), images=[jpeg])


TOOLS = [Sketch()]
