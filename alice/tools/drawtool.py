"""The `draw` tool: a model that sees the screen shows the user something on it, with its own marks.

`guide` (alice/tools/guidetool.py) works for a model that knows a control's number or its pixels. A live model only sees
pictures of the screen, made smaller; it gives places the way it is used to, as thousandths of the picture with the top
first, and several marks in one call. Each one is put on the control under it and goes along when the page is scrolled
(alice/hud/follow.py). Nothing is ever clicked or typed.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj
from alice.tools.computer import as_number

SHAPES = ("circle", "box", "arrow", "line", "highlight", "pen", "note", "number", "point")
MOST = 8  # marks in one call: more than this nobody can take in
KEEP, KEEP_MAX = 12.0, 60.0  # s
TAIL = 150  # px at k=1: how long an arrow is when only its target is given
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
                      "description": "Only when the user asks for one, or to tell marks apart."},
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
        follower.place([m.about for m in drawn])
        look = {**ondemand.guide_label(ctx.config), "label_near": True, "top": False}  # its label stands at the mark only
        tint = ondemand.guide_tint(ctx.config)
        said = []
        for m in drawn:
            m.settle()
            fields = {**look, "tint": m.tint or tint, "text": m.text, **m.fields}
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
            # a circle goes round the thing's corners, not through them
            gx, gy = ((r - l) * 0.12 + self.grow, (b - t) * 0.2 + self.grow) if self.kind == "circle" else (self.grow, self.grow)
            self.fields.update(x=round(l - gx), y=round(t - gy), w=round(r - l + 2 * gx), h=round(b - t + 2 * gy))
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
        fx, fy = self.fields.pop("from")
        dx, dy = fx - cx, fy - cy
        half_w, half_h = (r - l) / 2 + 6, (b - t) / 2 + 6
        scale = min(half_w / abs(dx) if dx else math.inf, half_h / abs(dy) if dy else math.inf, 1.0)
        self.fields.update(x1=round(fx), y1=round(fy), x2=round(cx + dx * scale), y2=round(cy + dy * scale))


class Picture:
    """Thousandths of the picture the model sees -> pixels of the desktop."""

    def __init__(self, area: dict[str, int] | None = None):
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
        self.k = max(1.0, min(2.0, self.height / 1080))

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
        from alice.hud.model import MAX_POINTS, read_seconds

        shape = str(m.get("shape") or "").strip().lower()
        if shape not in SHAPES:
            raise ToolError(f"unknown shape {shape!r}: one of {', '.join(SHAPES)}")
        text = str(m.get("text") or "").strip()
        tint = str(m.get("color") or ("yellow" if shape == "highlight" else ""))
        box = self.box(m["box"]) if m.get("box") else None
        raw = m.get("points") or []
        pts = [self.point(p) for p in (raw if isinstance(raw[0], (list, tuple)) else [raw])[:MAX_POINTS]] if raw else []
        key = f"guide:ink{next(_ids)}"
        fields: dict[str, Any] = {}
        kind, snap, grow = shape, True, 0.0
        if shape in ("circle", "box", "highlight"):
            if box is None:
                raise ToolError(f"{shape} needs box")
            about, grow = box, 4 * self.k if shape == "circle" else 0.0
        elif shape == "arrow":
            kind = "guide_arrow"
            if box is not None:
                about = box
                fields["from"] = pts[0] if pts else self._from(box)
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

    def _from(self, box: tuple[float, float, float, float]) -> tuple[float, float]:
        """Where an arrow to this thing comes from: the side with room, towards the middle of the screen."""
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        mx, my = self.left + self.width / 2, self.top + self.height / 2
        dx, dy = (mx - cx) or 1.0, (my - cy) or 1.0
        reach = TAIL * self.k
        return cx + math.copysign((box[2] - box[0]) / 2 + 0.75 * reach, dx), cy + math.copysign((box[3] - box[1]) / 2 + reach, dy)


def _around(pts: list[tuple[float, float]], by: float) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs) - by, min(ys) - by, max(xs) + by, max(ys) + by


TOOLS = [Draw()]
