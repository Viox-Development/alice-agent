"""What ALICE writes and draws on the screen herself: the words beside her pointer, and the marks she points things out with.

style.py holds the look of the HUD's own surfaces (the Island, the focus ring, the pointer); this module adds

- `Bubble`: what ALICE says, written beside her pointer as she says it. It stays as long as it takes to read, a long answer
  goes on page after page instead of growing over the screen, and it changes sides before it would leave the screen;
- the marks of the `draw` tool: a line, a highlighter, a freehand pen, a note and a number. Together with style.py's circle,
  box and arrow they are drawn on, the way a hand would, all in the one colour of her pointer unless the user asks.

Nothing here opens a window or knows about the operating system: window.py puts the pictures on the screen.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from alice.hud import style, writing
from alice.hud.model import Item, points_of, read_seconds

Screen = tuple[float, float, float, float]  # left, top, width, height

DRAW_ON = 0.34  # s: a stroke is drawn from its start to its end
STROKE = 3.2  # px at k=1
HEAD = 19.0  # px at k=1: how long an arrow's head is
GAP = 6.0  # px at k=1 between a thing and the line round it
EDGE = 1.4  # px at k=1: the light edge round a number, which often stands on a line
PEN_PAD = 18  # px at k=1 round a stroke: its width and its light


def screen_of(x: float, y: float, screens: list[Screen]) -> Screen:
    """The monitor a point is on; the nearest one for a point beside all of them."""
    def away(s: Screen) -> float:
        dx = max(s[0] - x, 0, x - (s[0] + s[2] - 1))
        dy = max(s[1] - y, 0, y - (s[1] + s[3] - 1))
        return math.hypot(dx, dy)

    return min(screens, key=away)


# ------------------------------------------------------------------ strokes
def smooth(pts: list[tuple[float, float]], per: int = 8) -> list[tuple[float, float]]:
    """A freehand line through its points without corners (Catmull-Rom)."""
    if len(pts) < 3:
        return pts
    out = [pts[0]]
    ends = [pts[0], *pts, pts[-1]]
    for i in range(1, len(ends) - 2):
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = ends[i - 1:i + 3]
        for j in range(1, per + 1):
            t = j / per
            out.append(tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3)
                             for a, b, c, d in ((x0, x1, x2, x3), (y0, y1, y2, y3))))
    return out


def part(pts: list[tuple[float, float]], share: float) -> list[tuple[float, float]]:
    """The first `share` (0..1) of a line's length."""
    if share >= 1 or len(pts) < 2:
        return pts
    steps = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    left = max(0.0, share) * sum(steps)
    out = [pts[0]]
    for (a, b), n in zip(zip(pts, pts[1:]), steps):
        if left <= n:
            t = left / n if n else 0.0
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            break
        out.append(b)
        left -= n
    return out


def loop(x: float, y: float, w: float, h: float, gap: float, n: int = 96) -> list[tuple[float, float]]:
    """Round a thing, from the upper left on, as a hand begins; the end meets the start. It is as round as it can be with
    the thing still inside: a circle round an icon, a flat oval that keeps close to a wide button, so that it never runs
    across what stands beside it."""
    a, b = w / 2, h / 2
    u, v = max(0.0, 1 - gap / a), max(0.0, 1 - gap / b)  # where the thing's corner is
    lo, hi = 2.0, 9.0
    if u ** lo + v ** lo > 0.94:
        for _i in range(20):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if u ** mid + v ** mid > 0.94 else (lo, mid)
    else:
        hi = lo
    out = []
    for i in range(n + 1):
        t = math.radians(-130 + 360 * i / n)
        c, d = math.cos(t), math.sin(t)
        r = (abs(c) ** hi + abs(d) ** hi) ** (-1 / hi)
        out.append((x + a + a * r * c, y + b + b * r * d))
    return out


def _dense(pts: list[tuple[float, float]], step: float) -> list[tuple[float, float]]:
    out = [pts[0]]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        n = max(1, math.ceil(math.dist((ax, ay), (bx, by)) / step))
        out += [(ax + (bx - ax) * i / n, ay + (by - ay) * i / n) for i in range(1, n + 1)]
    return out


def _body(img: Image.Image, pts: list[tuple[float, float]], widths: list[float]) -> None:
    """A line whose width changes along the way, with round ends. Pixels of `img`."""
    d = ImageDraw.Draw(img)
    for (ax, ay), (bx, by), wa, wb in zip(pts, pts[1:], widths, widths[1:]):
        length = math.dist((ax, ay), (bx, by))
        if length:
            nx, ny = (by - ay) / length / 2, (ax - bx) / length / 2
            d.polygon([(ax + nx * wa, ay + ny * wa), (bx + nx * wb, by + ny * wb), (bx - nx * wb, by - ny * wb),
                       (ax - nx * wa, ay - ny * wa)], fill=255)
    for (x, y), w in zip(pts, widths):
        d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=255)


def stroke(size: tuple[int, int], pts: list[tuple[float, float]], rgb: tuple[int, int, int], k: float,
           kind: str = "line") -> Image.Image:
    """One stroke with a soft light of its own colour round it, like the focus ring's: that, and not an outline, sets it off
    from what is under it. kind: "line" is even, "pen" is thinner where it begins and ends, "arrow" grows from its tail
    into its head."""
    W, H = size
    s = 2 if W * H > 700_000 else style.SS  # a ring round half the screen needs no finer edge than its size allows
    body = Image.new("L", (W * s, H * s), 0)
    tip: list[tuple[float, float]] = []
    if kind == "arrow" and len(pts) > 1:
        bx, by = pts[-1]
        back = next((p for p in reversed(pts) if math.dist(p, pts[-1]) > HEAD * 0.8 * k), pts[0])
        ang, reach = math.atan2(by - back[1], bx - back[0]), min(HEAD * k, 0.6 * math.dist(pts[0], pts[-1]))
        wing = lambda by_: (bx - reach * math.cos(ang + by_), by - reach * math.sin(ang + by_))  # noqa: E731
        neck = (bx - 0.74 * reach * math.cos(ang), by - 0.74 * reach * math.sin(ang))
        tip = [(bx, by), wing(-0.5), neck, wing(0.5)]
        pts = [*[p for p in pts if math.dist(p, pts[-1]) > reach], neck]
    line = _dense([(x * s, y * s) for x, y in pts], 4 * s)
    n = max(1, len(line) - 1)
    full = STROKE * k * s
    if kind == "arrow":
        widths = [full * (0.45 + 0.65 * (i / n) ** 0.8) for i in range(n + 1)]
    elif kind == "pen":
        ramp = max(1.0, min(n / 2, 26 * k * s / (4 * s)))
        widths = [full * (0.45 + 0.65 * min(1.0, i / ramp, (n - i) / ramp) ** 0.6) for i in range(n + 1)]
    else:
        widths = [full] * (n + 1)
    _body(body, line, widths)
    if tip:
        corners = [(x * s, y * s) for x, y in tip]
        d, soft = ImageDraw.Draw(body), 2.2 * k * s  # the corners are round
        d.polygon(corners, fill=255)
        _body(body, [*corners, corners[0]], [soft] * 5)
    body = body.resize(size, Image.LANCZOS)
    small = body.resize((max(1, W // 2), max(1, H // 2)), Image.BOX)
    glow = small.filter(ImageFilter.GaussianBlur(2.6 * k)).resize(size, Image.BILINEAR)
    rim = body.filter(ImageFilter.GaussianBlur(0.9 * k))
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    # the light; a breath of white that is only seen where the ground has the stroke's own colour; the stroke
    for mask, colour in ((glow.point(lambda v: min(84, v)), rgb), (rim.point(lambda v: v * 90 // 255), (255, 255, 255)),
                         (body, rgb)):
        layer = Image.new("RGBA", size, (*colour, 0))
        layer.putalpha(mask)
        out.alpha_composite(layer)
    return out


# ------------------------------------------------------------------ the marks
def _gap(v: Any) -> float | None:
    return min(200.0, max(0.0, float(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def path_of(it: Item, k: float = 1.0) -> list[tuple[float, float]]:
    """The line a mark is drawn along, on the screen; empty for what is no line."""
    d = it.data
    if it.kind == "pen":
        return smooth(points_of(d["points"]))
    if it.kind == "line":
        return [(float(d["x1"]), float(d["y1"])), (float(d["x2"]), float(d["y2"]))]
    if it.kind == "guide_arrow":
        bend = d.get("bend", 0.18)
        return style.arrow_curve(float(d["x1"]), float(d["y1"]), float(d["x2"]), float(d["y2"]),
                                 max(-0.6, min(0.6, float(bend))) if isinstance(bend, (int, float)) else 0.18)
    if it.kind == "circle":
        return loop(float(d["x"]), float(d["y"]), float(d["w"]), float(d["h"]),
                    gap if (gap := _gap(d.get("gap"))) is not None else GAP * k)
    return []


NOTE_W, NOTE_LINES = 300, 9  # px at k=1; more lines than this are not a note
BADGE = 25  # px at k=1


@lru_cache(maxsize=32)
def _note_lines(text: str, k: float, ek: float) -> tuple[tuple[tuple[str, str], ...], int, int]:
    """((what stands in front, line), ...), width, height. In front: "" | "-" a dot | "1." a number | "[ ]" / "[x]" a box."""
    body, room = style.font(round(14 * ek), 500, False), round(NOTE_W * k - 28 * ek)
    rows: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        mark = next((m for m in ("[x]", "[X]", "[ ]", "- ", "* ", "• ") if line.startswith(m)), "")
        rest = line[len(mark):].strip()
        head, dot, after = line.partition(" ")
        if not mark and dot and head[:-1].isdigit() and head[-1] in ".)" and len(head) < 4:
            mark, rest = head[:-1] + ".", after
        mark = {"[X]": "[x]", "- ": "-", "* ": "-", "• ": "-"}.get(mark, mark)
        for i, piece in enumerate(style._wrap(rest, body, room - (round(20 * ek) if mark else 0), 6)):
            rows.append((mark if i == 0 else " " if mark else "", piece))
    if len(rows) > NOTE_LINES:
        rows = [*rows[:NOTE_LINES - 1], (rows[NOTE_LINES - 1][0], rows[NOTE_LINES - 1][1].rstrip(".") + "…")]
    wide = max((style._tw(t, body, -0.01) + (20 * ek if m else 0) for m, t in rows), default=0)
    return tuple(rows), round(wide + 28 * ek), round((20 * len(rows) + 18) * ek)


def _note(it: Item, k: float) -> writing.Page:
    ek = k * style.LABEL_SIZES[style.label_style(it.data)[0]]
    bg = style.label_style(it.data)[1]
    rows, w, h = _note_lines(str(it.data["text"]), k, ek)
    bare = style._glass(w, h, round(min(18 * ek, h / 2)), False, 0.0, k, None, "light" if bg == "glass" else bg)
    m, rgb = round(style.MARGIN * k), style.tint_rgb(it.data.get("tint"))
    f, bold = style.font(round(14 * ek), 500, False), style.font(round(14 * ek), 600, False)
    x, in_, titled = m + 14 * ek, 20 * ek, len(rows) > 1 and not rows[0][0]
    at = [(m + (19 + 20 * i) * ek, x, writing.stops(line, bold if titled and i == 0 else f, -0.01, in_ if mark else 0.0))
          for i, (mark, line) in enumerate(rows)]
    full, warm = bare.copy(), bare.copy()
    _note_words(full, rows, x, m + 19 * ek, ek, k, f, bold, rgb, style.INK.get(bg, style.LABEL))
    _note_words(warm, rows, x, m + 19 * ek, ek, k, f, bold, rgb, rgb)
    return writing.Page(bare, full, warm, writing.rows(at, bare.height), k)


def _note_words(img: Image.Image, rows: tuple[tuple[str, str], ...], x: float, y: float, ek: float, k: float, f: Any, bold: Any,
                rgb: tuple[int, int, int], ink: tuple) -> None:
    d = ImageDraw.Draw(img)
    for i, (mark, line) in enumerate(rows):
        if mark == "-":
            r = 2.6 * ek
            _dot(img, x + 5 * ek, y, r, rgb)
        elif mark in ("[ ]", "[x]"):
            _box(img, x, y, 13 * ek, rgb, mark == "[x]", ink, k)
        elif mark.strip():
            style.text(d, (x, y), mark, bold, (*rgb, 255), "lm", -0.01)
        title = i == 0 and not mark and len(rows) > 1
        style.text(d, (x + (20 * ek if mark else 0), y), line, bold if title else f, (*ink, 255), "lm", -0.01)
        y += 20 * ek


def _dot(img: Image.Image, x: float, y: float, r: float, rgb: tuple[int, int, int], alpha: int = 255) -> None:
    n = max(3, math.ceil(r) * 2 + 4)
    big = Image.new("L", (n * 4, n * 4), 0)
    c = n * 2
    ImageDraw.Draw(big).ellipse([c - 4 * r, c - 4 * r, c + 4 * r, c + 4 * r], fill=alpha)
    layer = Image.new("RGBA", (n, n), (*rgb, 0))
    layer.putalpha(big.resize((n, n), Image.LANCZOS))
    img.alpha_composite(layer, (max(0, round(x - n / 2)), max(0, round(y - n / 2))))


def _box(img: Image.Image, x: float, y: float, a: float, rgb: tuple[int, int, int], ticked: bool, ink: tuple, k: float) -> None:
    n = round(a + 4)
    big = Image.new("RGBA", (n * 4, n * 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    box = [8, 8, 8 + 4 * a, 8 + 4 * a]
    d.rounded_rectangle(box, 14 * k, fill=(*rgb, 255) if ticked else None, outline=(*rgb, 255) if ticked else (*ink, 120),
                        width=round(5 * k))
    if ticked:
        d.line([(8 + 0.9 * a, 8 + 2.1 * a), (8 + 1.7 * a, 8 + 2.9 * a), (8 + 3.1 * a, 8 + 1.2 * a)], fill=(255, 255, 255, 255),
               width=round(7 * k), joint="curve")
    img.alpha_composite(big.resize((n, n), Image.LANCZOS), (round(x - 1), round(y - n / 2)))


def _badge(it: Item, k: float) -> Image.Image:
    size, z = round((BADGE + 2 * PEN_PAD) * k), 4
    img, c, r = Image.new("RGBA", (size, size), (0, 0, 0, 0)), size * z / 2, BADGE * k * z / 2
    rgb = ink_of(it)

    def disc(radius: float, dy: float = 0.0) -> Image.Image:
        m = Image.new("L", (size * z, size * z), 0)
        ImageDraw.Draw(m).ellipse([c - radius, c - radius + dy, c + radius, c + radius + dy], fill=255)
        return m.resize((size, size), Image.LANCZOS)

    for mask, colour in ((disc(r, 1.5 * k * z).filter(ImageFilter.GaussianBlur(2.5 * k)).point(lambda v: v * 60 // 255), (0, 0, 0)),
                         (disc(r), (255, 255, 255)), (disc(r - EDGE * k * z), rgb)):
        layer = Image.new("RGBA", img.size, (*colour, 0))
        layer.putalpha(mask)
        img.alpha_composite(layer)
    s = str(it.data["text"]).strip()[:3]
    f = style.font(round((14 if len(s) < 3 else 11) * k), 700, False)
    ImageDraw.Draw(img).text((size / 2, size / 2), s, font=f, fill=(*on_tint(rgb), 255), anchor="mm")
    return img


def ink_of(it: Item) -> tuple[int, int, int]:
    """A mark's colour: its tint, or white where the tint would not be seen on what is under it."""
    return (255, 255, 255) if it.data.get("ink") == "white" else style.tint_rgb(it.data.get("tint"))


def on_tint(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Text on a tint: white, or the dark ink where white would be hard to read (yellow, aqua)."""
    r, g, b = ((v / 255) ** 2.2 for v in rgb)
    return (255, 255, 255) if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.36 else style.SHARK


def place(key: str, it: Item, k: float, screens: list[Screen]) -> style.Sprite:
    """Where a mark's own small window goes, and how large it is."""
    d = it.data
    if it.kind == "note":
        ek = k * style.LABEL_SIZES[style.label_style(d)[0]]
        _rows, w, h = _note_lines(str(d["text"]), k, ek)
        x, y = float(d["x"]), float(d["y"])
        sx, sy, sw, sh = screen_of(x, y, screens)
        edge, m = 8 * k, round(style.MARGIN * k)
        near = d.get("beside")
        if near:  # next to the thing it is about, on the side with room
            left, top, right, bottom = (float(v) for v in near)
            sx, sy, sw, sh = screen_of((left + right) / 2, (top + bottom) / 2, screens)
            gap = 18 * k
            spots = [(right + gap, top - 6 * k), (left - gap - w, top - 6 * k), (left, bottom + gap), (left, top - gap - h)]
            x, y = next(((a, b) for a, b in spots if a >= sx + edge and b >= sy + edge and a + w <= sx + sw - edge
                         and b + h <= sy + sh - edge), spots[2])
        x = min(max(x, sx + edge), sx + sw - w - edge)
        y = min(max(y, sy + edge), sy + sh - h - edge)
        return style.Sprite(key, it, round(x) - m, round(y) - m, w + 2 * m, h + 2 * m)
    if it.kind == "badge":
        size = round((BADGE + 2 * PEN_PAD) * k)
        return style.Sprite(key, it, round(float(d["x"]) - size / 2), round(float(d["y"]) - size / 2), size, size)
    pad = round(PEN_PAD * k)
    if it.kind == "highlight":
        return style.Sprite(key, it, round(float(d["x"])) - pad, round(float(d["y"])) - pad,
                            round(float(d["w"])) + 2 * pad, round(float(d["h"])) + 2 * pad)
    pts = path_of(it, k)
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    x1, y1 = max(p[0] for p in pts), max(p[1] for p in pts)
    return style.Sprite(key, it, math.floor(x0) - pad, math.floor(y0) - pad, math.ceil(x1 - x0) + 2 * pad + 1,
                        math.ceil(y1 - y0) + 2 * pad + 1)


def page(it: Item, k: float) -> tuple[str, writing.Page]:
    """What is written on a note, and its pictures for writing it."""
    ek = k * style.LABEL_SIZES[style.label_style(it.data)[0]]
    rows, _w, _h = _note_lines(str(it.data["text"]), k, ek)
    return " ".join(("-" if mark else "") + line for mark, line in rows), _note(it, k)


KINDS = ("line", "highlight", "pen", "note", "badge", "circle", "guide_arrow")


def draws_on(sp: style.Sprite) -> bool:
    """Is it drawn from start to end? A very large one only fades in: it would cost a frame each time."""
    return sp.item.kind in ("line", "pen", "circle", "guide_arrow", "highlight") and sp.w * sp.h < 900_000


def draw(sp: style.Sprite, k: float, share: float = 1.0) -> Image.Image:
    """The mark, or the first `share` of it."""
    it, rgb = sp.item, ink_of(sp.item)
    if it.kind == "note":
        return _note(it, k).full
    if it.kind == "badge":
        return _badge(it, k)
    if it.kind == "highlight":
        img = Image.new("RGBA", (sp.w, sp.h), (0, 0, 0, 0))
        pad, grow = PEN_PAD * k, 3 * k
        box = (pad - grow, pad - grow, sp.w - pad + grow, sp.h - pad + grow)
        right = box[0] + (box[2] - box[0]) * max(0.02, share)
        style._shape(img, (box[0], box[1], right, box[3]), min(6 * k, sp.h / 4), (*rgb, 64), (*rgb, 0), 0)
        return img
    pts = part([(x - sp.x, y - sp.y) for x, y in path_of(it, k)], share)
    kind = "pen" if it.kind == "pen" else "arrow" if it.kind == "guide_arrow" and share > 0.35 else "line"
    return stroke((sp.w, sp.h), pts, rgb, k, kind)


# ------------------------------------------------------------------ what ALICE says, beside her pointer
BUBBLE_W, BUBBLE_LINES = 330, 4  # px at k=1; lines of one page
THINKING = 0.7  # s after your last word: from "I hear you" to "I'm thinking"


def pages(text: str, k: float) -> list[tuple[str, ...]]:
    """The words in lines, `BUBBLE_LINES` at a time. What is on a page stays there while the rest is still coming."""
    f = style.font(round(15 * k), 500, False)
    lines = style._wrap(text, f, round((BUBBLE_W - 30) * k), 400)
    return [tuple(lines[i:i + BUBBLE_LINES]) for i in range(0, len(lines), BUBBLE_LINES)]


@lru_cache(maxsize=16)
def _words(lines: tuple[str, ...], w: int, h: int, k: float, ink: tuple, rgb: tuple[int, int, int]) -> writing.Page:
    f = style.font(round(15 * k), 500, False)

    def with_ink(colour: tuple) -> Image.Image:
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d, y = ImageDraw.Draw(img), 21 * k
        for line in lines:
            style.text(d, (15 * k, y), line, f, (*colour, 255), "lm", -0.012)
            y += 21 * k
        return img

    at = [(21 * k * (i + 1), 15 * k, writing.stops(line, f, -0.012)) for i, line in enumerate(lines)]
    return writing.Page(Image.new("RGBA", (w, h), (*ink, 0)), with_ink(ink), with_ink(rgb), writing.rows(at, h), k)


class Bubble:
    """The surface beside ALICE's pointer. `update` takes the newest `say` item, `frame` gives its picture."""

    def __init__(self, k: float):
        self.k = k
        self.turn: Any = None  # one answer: its words come in pieces under the same number
        self.text = ""
        self.state = ""
        self.page = 0
        self.page_at = 0.0
        self.seq = -1
        self.heard_at = 0.0
        self.shown_at: float | None = None
        self.gone_at: float | None = None
        self.bg = "light"
        self.rgb = style.BRAND_BLUE
        self.w, self.h = style.Spring(44 * k, 420, 38), style.Spring(34 * k, 420, 38)
        self.last_t: float | None = None
        self.side = (1, 1)
        self.hand = writing.Hand()
        self.still = False  # no motion is wanted: her words are there at once, in a surface of their size
        self._written: tuple[Any, int] | None = None

    @property
    def active(self) -> bool:
        return self.shown_at is not None

    def update(self, it: Item | None, now: float) -> None:
        if it is None:
            if self.active and self.gone_at is None:
                self.gone_at = now
            return
        if it.seq == self.seq and self.gone_at is None:
            return
        self.seq = it.seq
        state = "heard" if it.data.get("state") == "heard" else "say"
        words = " ".join(str(it.data.get("text") or "").split()) if state == "say" else ""
        if it.data.get("turn") != self.turn or not self.active or (state == "say" and self.state != "say"):
            self.page, self.page_at = 0, now
        self.turn, self.text = it.data.get("turn"), words
        if state == "heard":
            self.heard_at = now
        self.state = state
        self.bg = style.label_style(it.data)[1]
        self.rgb = style.tint_rgb(it.data.get("tint"))
        fresh = not self.active
        if fresh or self.gone_at is not None:
            self.shown_at, self._written = now, None
        self.gone_at = None
        w, h = self._size(now)
        self.w.target, self.h.target = w, h
        if fresh:
            self.w.x, self.h.x, self.w.v, self.h.v = w, h, 0.0, 0.0

    def lines(self, now: float) -> tuple[str, ...]:
        """The page to read now."""
        all_of = pages(self.text, self.k)
        if not all_of:
            return ()
        self.page = min(self.page, len(all_of) - 1)
        if self.page < len(all_of) - 1 and now - self.page_at >= read_seconds(" ".join(all_of[self.page])):
            self.page, self.page_at = self.page + 1, now
        return all_of[self.page]

    def _size(self, now: float) -> tuple[float, float]:
        k = self.k
        if self.state == "heard":
            return 50 * k, 34 * k
        lines, f = self.lines(now), style.font(round(15 * k), 500, False)
        wide = max((style._tw(line, f, -0.012) for line in lines), default=0)
        return max(44 * k, wide + 30 * k), (21 * len(lines) + 21) * k

    def spot(self, tip: tuple[float, float], w: float, h: float, screens: list[Screen]) -> tuple[float, float]:
        """Its upper left corner: below and right of the pointer, or on the other side where that would leave the screen."""
        k, (x, y) = self.k, tip
        sx, sy, sw, sh = screen_of(x, y, screens)
        edge = 8 * k
        right, below = x + 20 * k, y + 22 * k
        left = right if right + w <= sx + sw - edge else x - 10 * k - w
        top = below if below + h <= sy + sh - edge else y - 10 * k - h
        return min(max(left, sx + edge), sx + sw - w - edge), min(max(top, sy + edge), sy + sh - h - edge)

    def frame(self, now: float, tip: tuple[float, float], screens: list[Screen]) -> tuple[Image.Image | None, int, int, bool]:
        """(picture, left, top, is it moving)."""
        if self.shown_at is None:
            return None, 0, 0, False
        k = self.k
        alpha = style.ease_out((now - self.shown_at) / 0.16)
        if self.gone_at is not None:
            out = (now - self.gone_at) / style.FADE_OUT
            if out >= 1:
                self.shown_at = self.gone_at = self.last_t = None
                return None, 0, 0, False
            alpha *= 1 - style.ease_out(out)
        else:
            self.w.target, self.h.target = self._size(now)
        if self.still:
            self.w.settle(), self.h.settle()
        dt = 1 / 60 if self.last_t is None else now - self.last_t
        self.last_t = now
        moving = any([self.w.step(dt), self.h.step(dt)]) or alpha < 0.999 or self.state == "heard"
        w, h = max(8, round(self.w.x)), max(8, round(self.h.x))
        bg = "light" if self.bg == "glass" else self.bg
        img = style._glass(w, h, round(min(21 * k, h / 2)), False, 0.0, k, None, bg).copy()
        m = round(style.MARGIN * k)
        if self.state == "heard":
            self._waiting(img, m, w, h, now)
        else:
            ink = style.INK.get(bg, style.LABEL)
            full = [round(v.target) for v in (self.w, self.h)]
            lines = self.lines(now)
            page = _words(lines, max(1, full[0]), max(1, full[1]), k, ink, self.rgb)
            self.hand.write(" ".join(lines), now, again=(self.turn, self.page) != self._written, still=self.still)
            self._written = (self.turn, self.page)
            writes = self.hand.busy(now)
            words, moving = page.at(self.hand.letters(now)) if writes else page.full, moving or writes
            img.alpha_composite(words.crop((0, 0, min(words.width, w), min(words.height, h))), (m, m))
        x, y = self.spot(tip, w, h, screens)
        return style._with_alpha(img, alpha), round(x) - m, round(y) - m, moving

    def _waiting(self, img: Image.Image, m: int, w: int, h: int, now: float) -> None:
        """She hears you: bars that move like a voice. Then she thinks: three dots, one after the other."""
        k, cx, cy = self.k, m + w / 2, m + h / 2
        if now - self.heard_at < THINKING:
            d, beat = ImageDraw.Draw(img), 0.0 if self.still else now
            for i in range(4):
                a = (4 + 5 * abs(math.sin(beat * 7 + i * 1.1))) * k
                x = cx + (i - 1.5) * 6 * k
                d.rounded_rectangle([x - 1.4 * k, cy - a, x + 1.4 * k, cy + a], 1.4 * k, fill=(*self.rgb, 255))
            return
        for i in range(3):
            glow = 0.5 + 0.5 * math.sin(now * 5 - i * 0.9)
            _dot(img, cx + (i - 1) * 10 * k, cy, 3 * k, self.rgb, round(90 + 165 * glow))
