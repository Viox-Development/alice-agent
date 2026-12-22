"""The `draw` tool: a model that sees the screen shows the user something on it, with its own marks.

`guide` (alice/tools/guidetool.py) works for a model that knows a control's number or its pixels. A live model only sees
pictures of the screen, made smaller; it gives places the way it is used to, as thousandths of the picture with the top
first, and several marks in one call. Each one is put on the control under it and goes along when the page is scrolled
(alice/hud/follow.py). Nothing is ever clicked or typed.
"""

from __future__ import annotations

import itertools
import math
import threading
from typing import Any

from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj
from alice.tools.computer import as_number

SHAPES = ("circle", "box", "arrow", "line", "highlight", "pen", "note", "number", "point")
PLAIN = ("point", "note")  # these don't depend on what is under them
LOOK_WAIT = 0.25  # s: a slower picture of the screen is not waited for
MOST = 8  # marks in one call: more than this nobody can take in
KEEP, KEEP_MAX = 12.0, 60.0  # s
TAIL = 104  # px at k=1: how far away an arrow begins when only its target is given
_ids = itertools.count(1)


class Draw(Tool):
    name = "draw"
    description = (
        "Show the user something on their own screen: your marks are drawn over whatever is there. Never clicks or types.\n"
        "- Use it: when they ask where something is, how something is done, what something means or which one you mean, and "
        "whenever pointing is quicker than describing. Also when they ask you to draw or write on the screen.\n"
        "- Places are 0-1000 of the newest whole picture of the screen, top first: box = [top, left, bottom, right], a point = "
        "[y, x]. Fit the box tightly to the one thing you mean.\n"
        "- circle, box, highlight: round or over a thing (box). arrow: to a thing (box), or from the first point to the last. "
        "line, pen: through the points, pen is freehand. number: a numbered dot at a thing, for steps. note: a few "
        "lines beside a thing or at a point; lines may begin with \"- \", \"1. \", \"[ ] \" or \"[x] \". "
        "point: your own pointer goes there, and what you say appears beside it.\n"
        "- The marks fade by themselves. clear = true takes the earlier ones off first; alone, it only does that."
    )
    parameters = obj({
        "marks": {"type": "array", "description": f"At most {MOST}, drawn together.", "items": {"type": "object", "properties": {
            "shape": {"type": "string", "enum": list(SHAPES), "description": "What to draw."},
            "box": {"type": "array", "items": {"type": "number"}, "description": "[top, left, bottom, right]"},
            "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}, "description": "[[y, x], ...]"},
            "text": {"type": "string", "description": "A short label in the user's language; the lines of a note; the number."},
            "color": {"type": "string", "enum": ["aqua", "blue", "green", "yellow", "orange", "pink", "violet", "red"],
                      "description": "Only when the user asks for one: your marks have your pointer's colour."},
        }, "required": ["shape"]}},
        "seconds": {"type": "number", "description": "How long they stay, up to 60. Default 12."},
        "clear": {"type": "boolean", "description": "Take your earlier marks off first."},
    })
    risk = READ  # draws on ALICE's own layer only: allowed in every mode

    def run(self, ctx: ToolContext, marks: Any = None, seconds: float | None = None, clear: bool = False) -> ToolResult:
        from alice.hud import client, ondemand
        from alice.hud.companion import ALICE

        if marks is not None and not isinstance(marks, list):
            marks = [marks]
        if clear:
            ALICE.wipe()
            if not marks:
                return ToolResult("your marks are off the screen")
        if not marks:
            raise ToolError("give marks: [{shape, box or points, text}], or clear = true")
        why = ondemand.ensure(ctx.config)
        if why:
            return ToolResult(why, is_error=True)
        ALICE.hook()
        life = KEEP if seconds is None else max(2.0, min(as_number(seconds, "seconds"), KEEP_MAX))
        see = Picture()
        drawn, wrong = [], []
        for i, raw in enumerate(marks[:MOST], 1):
            try:
                drawn.append(see.mark(raw if isinstance(raw, dict) else {}, life))
            except ToolError as e:
                wrong.append(f"mark {i} not drawn: {e}")
        if len(marks) > MOST:
            wrong.append(f"only the first {MOST} were drawn")
        follower, group = ALICE.follower, ALICE.follower.group()
        for m in drawn:
            m.about.group = group
        looks = [m.about.rect for m in drawn if m.shape not in PLAIN]
        eyes = threading.Thread(target=see.look, args=(looks,), daemon=True) if looks else None
        if eyes is not None:  # beside the search for the controls: the user waits for the longer of the two only
            eyes.start()
        follower.place([m.about for m in drawn])
        if eyes is not None:
            eyes.join(LOOK_WAIT)
        look = {**ondemand.guide_label(ctx.config), "label_near": True, "top": False}  # its label stands at the mark only
        tint = _tint(ctx)
        said = []
        for m in drawn:
            m.settle()
            fields = {**look, "tint": m.tint or tint, "text": m.text, **m.fields}
            if not m.tint and m.shape not in PLAIN and see.hides(m.about.rect, tint):
                fields["ink"] = "white"
            client.show(m.kind, ttl=m.life, id=m.about.key, severity="info", **fields)
            on = f' on "{m.about.name}"' if m.about.name else ""
            said.append(m.shape + on)
        if not drawn:
            return ToolResult("; ".join(wrong), is_error=True)
        text = "drawn: " + ", ".join(said) + ". The user sees it now; your pictures of the screen don't show your marks."
        if any(m.about.name for m in drawn):
            text += " If a name is not the thing you meant, clear and draw again with a tighter box."
        return ToolResult(". ".join([text.rstrip("."), *wrong]) + ".")


class _Drawn:
    def __init__(self, shape: str, kind: str, text: str, tint: str, about: Any, life: float, fields: dict[str, Any],
                 grow: float = 0.0):
        self.shape, self.kind, self.text, self.tint = shape, kind, text, tint
        self.about, self.life, self.fields, self.grow = about, life, fields, grow
        self.asked = about.rect

    def settle(self) -> None:
        """The control's own box is known now: the mark goes on it."""
        l, t, r, b = self.about.rect
        if self.kind in ("circle", "box", "highlight"):
            g = self.grow  # a circle keeps close to the thing: what stands beside it stays free
            if g and max(r - l, b - t) < 1.6 * min(r - l, b - t):  # room to be round, where the thing is about square
                g += min(16.0, max(0.0, 0.1 * (min(r - l, b - t) - 40)))
                self.fields["gap"] = round(g, 1)
            self.fields.update(x=round(l - g), y=round(t - g), w=round(r - l + 2 * g), h=round(b - t + 2 * g))
        elif self.shape == "point":
            # its tip on the thing, below the middle: the words on it can still be read
            fx, fy = (0.6, 0.72) if r - l > 8 else (0.5, 0.5)
            self.fields.update(x=round(l + fx * (r - l)), y=round(t + fy * (b - t)))
        elif self.shape == "number":
            self.fields.update(x=round(l + min(10, 0.2 * (r - l))), y=round(t)) if r - l > 8 else self.fields.update(x=round((l + r) / 2), y=round((t + b) / 2))
        elif self.shape == "note" and "beside" in self.fields:
            self.fields["beside"] = [round(v) for v in self.about.rect]
        elif self.shape == "arrow" and "from" in self.fields:
            self.aim()

    def aim(self) -> None:
        """An arrow ends at the edge of its target, on the side it comes from."""
        l, t, r, b = self.about.rect
        cx, cy = (l + r) / 2, (t + b) / 2
        start = self.fields.pop("from")
        if not isinstance(start, tuple):  # none was given
            self.fields.update(start.way_to(self.about.rect))
            return
        fx, fy = start
        dx, dy = fx - cx, fy - cy
        half_w, half_h = (r - l) / 2 + 6, (b - t) / 2 + 6
        scale = min(half_w / abs(dx) if dx else math.inf, half_h / abs(dy) if dy else math.inf, 1.0)
        self.fields.update(x1=round(fx), y1=round(fy), x2=round(cx + dx * scale), y2=round(cy + dy * scale))


class Picture:
    """Thousandths of the picture the model sees -> pixels of the desktop."""

    def __init__(self, area: dict[str, int] | None = None):
        from alice.hud.style import display_scale, scale_for

        if area is None:
            from alice.computer_agent import Screen
            from alice.tools.computer import _dpi_aware
            from alice.tools.imaging import screen_capture

            _dpi_aware()
            try:
                with screen_capture() as sct:
                    area = dict(Screen._monitor(sct))
            except Exception as e:  # noqa: BLE001 - no screen to measure
                raise ToolError(f"the screen can't be measured here: {e}") from None
        self.left, self.top, self.width, self.height = area["left"], area["top"], area["width"], area["height"]
        self.k = scale_for(self.height, display_scale())  # as the HUD's own
        self._seen: list[tuple[Any, float, float]] = []  # (picture, left, top) of the places drawn on

    def point(self, p: Any) -> tuple[float, float]:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise ToolError("a point is [y, x], each 0-1000 of the picture")
        y, x = (min(1000.0, max(0.0, as_number(v, "points"))) for v in p)
        return self.left + x / 1000 * self.width, self.top + y / 1000 * self.height

    def box(self, v: Any) -> tuple[float, float, float, float]:
        if not isinstance(v, (list, tuple)) or len(v) != 4:
            raise ToolError("box is [top, left, bottom, right], each 0-1000 of the picture")
        (x0, y0), (x1, y1) = self.point(v[:2]), self.point(v[2:])
        if x1 - x0 < 1 or y1 - y0 < 1:
            raise ToolError("the box is empty: [top, left, bottom, right]")
        return x0, y0, x1, y1

    def mark(self, m: dict[str, Any], life: float) -> _Drawn:
        import time

        from alice.hud.follow import Mark
        from alice.hud.ink import GAP
        from alice.hud.model import MAX_POINTS, read_seconds

        shape = str(m.get("shape") or "").strip().lower()
        if shape not in SHAPES:
            raise ToolError(f"unknown shape {shape!r}: one of {', '.join(SHAPES)}")
        text = str(m.get("text") or "").strip()
        tint = str(m.get("color") or "")
        box = self.box(m["box"]) if m.get("box") else None
        raw = m.get("points") or []
        pts = [self.point(p) for p in (raw if isinstance(raw[0], (list, tuple)) else [raw])[:MAX_POINTS]] if raw else []
        key = f"guide:ink{next(_ids)}"
        fields: dict[str, Any] = {}
        kind, snap, grow = shape, True, 0.0
        if shape in ("circle", "box", "highlight"):
            if box is None:
                raise ToolError(f"{shape} needs box")
            about, grow = box, GAP * self.k if shape == "circle" else 0.0
        elif shape == "arrow":
            kind = "guide_arrow"
            if box is not None:
                about = box
                fields["from"] = pts[0] if pts else self
            elif len(pts) >= 2:
                about, snap = _around(pts[-1:], 12), False
                (x1, y1), (x2, y2) = pts[0], pts[-1]
                if math.dist(pts[0], pts[-1]) < 10:
                    raise ToolError("the arrow has no length")
                fields.update(x1=round(x1), y1=round(y1), x2=round(x2), y2=round(y2))
            else:
                raise ToolError("arrow needs box, or two points")
        elif shape in ("line", "pen"):
            if len(pts) < 2 and box is not None:
                pts = [(box[0], box[3]), (box[2], box[3])]  # under the thing
            if len(pts) < 2 or max(math.dist(p, pts[0]) for p in pts) < 4:
                raise ToolError(f"{shape} needs at least two points")
            about, snap = _around(pts, 6), False
            if shape == "line" and len(pts) == 2:
                fields.update(x1=round(pts[0][0]), y1=round(pts[0][1]), x2=round(pts[1][0]), y2=round(pts[1][1]))
            else:
                kind = "pen"
                fields["points"] = [[round(x), round(y)] for x, y in pts]
        else:  # note, number, point
            if box is None and not pts:
                raise ToolError(f"{shape} needs box or a point")
            about = box if box is not None else _around(pts[:1], 3)
            snap = box is not None
            if shape == "note":
                if not text:
                    raise ToolError("a note needs text")
                text = text[:400]
                life = min(KEEP_MAX, max(life, 2 + read_seconds(text)))
                fields.update(x=round(about[0]), y=round(about[1]))
                if box is not None:
                    fields["beside"] = [round(v) for v in box]
            elif shape == "number":
                kind, text = "badge", text[:3] or "1"
            else:
                kind, text = "cursor", ""
                fields.update(action="point", name="ALICE")
        if shape != "note":
            text = " ".join(text.split())[:90]
        return _Drawn(shape, kind, text, tint, Mark(key, about, time.monotonic() + life, snap=snap), life, fields, grow)

    def way_to(self, box: tuple[float, float, float, float]) -> dict[str, Any]:
        """An arrow to this thing that ends at the middle of one of its sides, coming straight at it. Of the ways that fit on
        the screen it takes the one over the emptiest place, so it doesn't run across the text or the button next door."""
        l, t, r, b = box
        cx, cy, far, side, gap = (l + r) / 2, (t + b) / 2, TAIL * self.k, 0.5 * TAIL * self.k, 5 * self.k
        ways = []
        for sx in (-1, 1):  # from the left, from the right
            for sy in (1, -1):
                ways.append(((l - gap if sx < 0 else r + gap) + sx * far, cy + sy * side, l - gap if sx < 0 else r + gap, cy))
        for sy in (1, -1):  # from below, from above
            for sx in (-1, 1):
                ways.append((cx + sx * side, (b + gap if sy > 0 else t - gap) + sy * far, cx, b + gap if sy > 0 else t - gap))
        edge = 10 * self.k
        fits = [w for w in ways if self.left + edge <= w[0] <= self.left + self.width - edge
                and self.top + edge <= w[1] <= self.top + self.height - edge] or ways
        busy = self._busy((min(w[0] for w in ways), min(w[1] for w in ways), max(w[0] for w in ways), max(w[1] for w in ways)))
        mid = self.left + self.width / 2, self.top + self.height / 2

        def cost(w: tuple[float, float, float, float]) -> tuple[float, float]:
            return round(busy(_curve(*w)), 1), math.dist(w[:2], mid)

        x1, y1, x2, y2 = min(fits, key=cost)
        return {"x1": round(x1), "y1": round(y1), "x2": round(x2), "y2": round(y2), "bend": round(_bend(x1, y1, x2, y2), 3)}

    # -------------------------------------------------------------- what is there already
    def look(self, rects: list[tuple[float, float, float, float]]) -> None:
        """The places that are drawn on, with room for an arrow beside each: in one picture unless they are far apart."""
        by = 1.2 * TAIL * self.k
        areas = [(l - by, t - by, r + by, b + by) for l, t, r, b in rects]
        whole = tuple(f(a[i] for a in areas) for i, f in enumerate((min, min, max, max)))
        if (whole[2] - whole[0]) * (whole[3] - whole[1]) <= 3e6:
            areas = [whole]
        self._seen = [got for a in areas if (got := self._grab(a)) is not None]

    def _grab(self, area: tuple[float, float, float, float]) -> tuple[Any, float, float] | None:
        from PIL import Image

        from alice.tools.imaging import screen_capture

        x0, y0 = max(self.left, math.floor(area[0])), max(self.top, math.floor(area[1]))
        w = min(self.left + self.width, math.ceil(area[2])) - x0
        h = min(self.top + self.height, math.ceil(area[3])) - y0
        if w < 4 or h < 4:
            return None
        try:
            with screen_capture() as sct:
                raw = sct.grab({"left": x0, "top": y0, "width": w, "height": h})
            return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), x0, y0
        except Exception:  # noqa: BLE001 - no picture: the marks are drawn as if on an empty place
            return None

    def _part(self, area: tuple[float, float, float, float]) -> tuple[Any, float, float] | None:
        """What was seen there; None when it was not looked at or the picture did not come in time."""
        cx, cy = (area[0] + area[2]) / 2, (area[1] + area[3]) / 2
        for img, x0, y0 in self._seen:
            if x0 <= cx < x0 + img.width and y0 <= cy < y0 + img.height:
                l, t = max(0, math.floor(area[0] - x0)), max(0, math.floor(area[1] - y0))
                r, b = min(img.width, math.ceil(area[2] - x0)), min(img.height, math.ceil(area[3] - y0))
                return (img.crop((l, t, r, b)), x0 + l, y0 + t) if r - l >= 4 and b - t >= 4 else None
        return None

    def hides(self, rect: tuple[float, float, float, float], tint: str) -> bool:
        """Has the place nearly the colour of the mark?"""
        from PIL import Image

        from alice.hud.style import tint_rgb

        by = 8 * self.k
        got = self._part((rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by))
        if got is None:
            return False
        small = got[0].resize((8, 8), Image.BOX)
        ring = [small.getpixel((x, y)) for x in range(8) for y in range(8) if x in (0, 7) or y in (0, 7)]
        near = sum(math.dist(p, tint_rgb(tint)) < 105 for p in ring)
        return near > len(ring) / 2

    def _busy(self, area: tuple[float, float, float, float]) -> Any:
        """How much there is to see along a line, 0 = an empty place."""
        from PIL import Image, ImageFilter

        got = self._part((area[0] - 8, area[1] - 8, area[2] + 8, area[3] + 8))
        if got is None:
            return lambda pts: 0.0
        img, x0, y0 = got
        cell = max(1, round(8 * self.k))
        seen = img.convert("L").filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 40 else 0)
        seen = seen.resize((max(1, seen.width // cell), max(1, seen.height // cell)), Image.BOX)

        def along(pts: list[tuple[float, float]]) -> float:
            at = [(int((x - x0) / cell), int((y - y0) / cell)) for x, y in pts[:-3]]  # the end is at the thing itself
            found = [seen.getpixel(p) for p in at if 0 <= p[0] < seen.width and 0 <= p[1] < seen.height]
            return sum(found) / 255 / max(1, len(found))

        return along


def _bend(x1: float, y1: float, x2: float, y2: float) -> float:
    """style.arrow_curve's bend for an arrow that arrives straight at the side it ends on."""
    dx, dy = x2 - x1, y2 - y1
    return dy / 2 / dx if abs(dx) >= abs(dy) else -dx / 2 / dy


def _curve(x1: float, y1: float, x2: float, y2: float) -> list[tuple[float, float]]:
    from alice.hud.style import arrow_curve

    return arrow_curve(x1, y1, x2, y2, _bend(x1, y1, x2, y2))


def _tint(ctx: ToolContext) -> str:
    """Her pointer's colour, so that all of it is from one hand; or the one chosen for drawings in Settings."""
    from alice.hud import ondemand
    from alice.hud.companion import tint_of

    chosen = ondemand.guide_tint(ctx.config)
    return chosen if chosen != "aqua" else tint_of(ctx)


def _around(pts: list[tuple[float, float]], by: float) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs) - by, min(ys) - by, max(xs) + by, max(ys) + by


TOOLS = [Draw()]
