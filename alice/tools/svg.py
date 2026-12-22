"""A small SVG reader: the shapes of a drawing as lines of points, for ALICE's hands (alice/tools/sketch.py).

A language model has seen far more pictures written as SVG than as mouse movements, so that is the form in which it is
asked for a drawing. What a pen can do is read here: path (every command), circle, ellipse, rect, line, polyline, polygon
and text, in groups with transforms and inherited colours. Filters, gradients and pictures have no meaning for a pen: a
gradient becomes its first colour, the rest is left out.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterator
from xml.etree import ElementTree

Point = tuple[float, float]
Colour = tuple[int, int, int]
Matrix = tuple[float, float, float, float, float, float]

ONE: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_CHARS = 60_000
MAX_SHAPES = 400
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_SKIPPED = {"defs", "clipPath", "mask", "pattern", "symbol", "marker", "title", "desc", "metadata", "style", "script",
            "linearGradient", "radialGradient", "filter", "image", "foreignObject"}
_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


class BadSvg(ValueError):
    """Nothing in it can be drawn; the text says why."""


@dataclass
class Shape:
    lines: list[list[Point]] = field(default_factory=list)  # in the units of the viewBox
    closed: list[bool] = field(default_factory=list)
    fill: Colour | None = None
    stroke: Colour | None = None
    width: float = 0.0  # 0 = not said: as broad as the pen
    even_odd: bool = False
    text: str = ""  # letters, written from `lines[0][0]` on (the left end of the line they stand on)
    size: float = 0.0
    hand: bool = False  # in a handwriting face
    turn: float = 0.0  # degrees


@dataclass
class Drawing:
    box: tuple[float, float, float, float]  # left, top, width, height of the viewBox
    shapes: list[Shape]


def _times(m: Matrix, n: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    g, h, i, j, k, o = n
    return a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j, a * k + c * o + e, b * k + d * o + f


def _at(m: Matrix, p: Point) -> Point:
    return m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5]


def _transform(text: str) -> Matrix:
    m = ONE
    for name, inner in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in _NUMBER.findall(inner)]
        if name == "matrix" and len(v) == 6:
            n: Matrix = (v[0], v[1], v[2], v[3], v[4], v[5])
        elif name == "translate" and v:
            n = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale" and v:
            n = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = (v[1], v[2]) if len(v) > 2 else (0.0, 0.0)
            n = _times(_times((1, 0, 0, 1, x, y), (c, s, -s, c, 0, 0)), (1, 0, 0, 1, -x, -y))
        elif name == "skewX" and v:
            n = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewY" and v:
            n = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        m = _times(m, n)
    return m


# ------------------------------------------------------------------ curves
PIECES = 24  # of one curve: round at any size a screen has. Points that a straight line doesn't need go later (sketch.py)


def _bezier(*p: Point) -> list[Point]:
    """The curve without its first point."""
    out = []
    for i in range(1, PIECES + 1):
        t, row = i / PIECES, list(p)
        while len(row) > 1:
            row = [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for a, b in zip(row, row[1:])]
        out.append(row[0])
    return out


def _arc(a: Point, rx: float, ry: float, tilt: float, large: bool, sweep: bool, b: Point) -> list[Point]:
    """An elliptical arc of a path (SVG 1.1, F.6.5), without its first point."""
    rx, ry = abs(rx), abs(ry)
    if a == b:
        return []
    if not rx or not ry:
        return [b]
    c, s = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    dx, dy = (a[0] - b[0]) / 2, (a[1] - b[1]) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    big = (x / rx) ** 2 + (y / ry) ** 2
    if big > 1:  # too small to reach: as large as needed
        rx, ry = rx * math.sqrt(big), ry * math.sqrt(big)
    over = (rx * y) ** 2 + (ry * x) ** 2
    k = math.sqrt(max(0.0, ((rx * ry) ** 2 - over) / over)) * (-1 if large == sweep else 1)
    cx, cy = k * rx * y / ry, -k * ry * x / rx
    mx, my = c * cx - s * cy + (a[0] + b[0]) / 2, s * cx + c * cy + (a[1] + b[1]) / 2
    start = math.atan2((y - cy) / ry, (x - cx) / rx)
    way = math.atan2((-y - cy) / ry, (-x - cx) / rx) - start
    if sweep and way < 0:
        way += 2 * math.pi
    elif not sweep and way > 0:
        way -= 2 * math.pi
    n = max(4, round(abs(way) / (math.pi / 30)))
    out = []
    for i in range(1, n + 1):
        t = start + way * i / n
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        out.append((c * ex - s * ey + mx, s * ex + c * ey + my))
    out[-1] = b
    return out


def _ring(cx: float, cy: float, rx: float, ry: float) -> list[Point]:
    n = 60
    ring = [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]
    return [*ring, ring[0]]


def _tokens(d: str) -> Iterator[tuple[str, list[float]]]:
    """(command, its numbers), one set of numbers each. The two flags of an arc may be written without a space, "0 01-3"."""
    for letter, inner in re.findall(r"([MmLlHhVvCcSsQqTtAaZz])([^MmLlHhVvCcSsQqTtAaZz]*)", d):
        want = _ARGS[letter.upper()]
        if not want:
            yield letter, []
            continue
        row: list[float] = []
        at = 0
        while True:
            gap = re.compile(r"[\s,]*").match(inner, at)
            at = gap.end() if gap else at
            flag = letter in "Aa" and len(row) % 7 in (3, 4)
            found = re.compile(r"[01]").match(inner, at) if flag else _NUMBER.match(inner, at)
            if found is None:
                break
            row.append(float(found.group()))
            at = found.end()
        for i in range(0, len(row) - want + 1, want):
            # The numbers after those of a "move" are lines
            yield ("Ll"["Mm".index(letter)] if letter in "Mm" and i else letter), row[i:i + want]


def path(d: str) -> tuple[list[list[Point]], list[bool]]:
    lines: list[list[Point]] = []
    closed: list[bool] = []
    at: Point = (0.0, 0.0)
    begin = at
    mirror: Point | None = None  # the last control point, for S and T
    last = ""

    def on() -> list[Point]:
        if not lines or closed[-1]:
            lines.append([at])
            closed.append(False)
        return lines[-1]

    for letter, v in _tokens(d):
        up = letter.upper()
        ox, oy = at if letter.islower() else (0.0, 0.0)
        p = [(v[i] + ox, v[i + 1] + oy) for i in range(0, len(v) - 1, 2)] if up not in "HVAZ" else []
        if up == "M":
            at = begin = p[0]
            lines.append([at])
            closed.append(False)
        elif up == "Z":
            if lines and not closed[-1]:
                if math.dist(lines[-1][-1], begin) > 1e-6:
                    lines[-1].append(begin)
                closed[-1] = True
            at = begin
        else:
            row = on()
            if up == "L":
                row.append(p[0])
            elif up == "H":
                row.append((v[0] + ox, at[1]))
            elif up == "V":
                row.append((at[0], v[0] + oy))
            elif up in "CS":
                if up == "S":
                    p.insert(0, (2 * at[0] - mirror[0], 2 * at[1] - mirror[1]) if mirror and last in "CS" else at)
                row += _bezier(at, *p)
                mirror = p[1]
            elif up in "QT":
                if up == "T":
                    p.insert(0, (2 * at[0] - mirror[0], 2 * at[1] - mirror[1]) if mirror and last in "QT" else at)
                row += _bezier(at, *p)
                mirror = p[0]
            elif up == "A":
                row += _arc(at, v[0], v[1], v[2], v[3] != 0, v[4] != 0, (v[5] + ox, v[6] + oy))
            at = row[-1]
        last = up
    keep = [i for i, row in enumerate(lines) if len(row) > 1]
    return [lines[i] for i in keep], [closed[i] or math.dist(lines[i][0], lines[i][-1]) < 1e-6 for i in keep]


# ------------------------------------------------------------------ the elements
def _name(el: Any) -> str:
    return str(el.tag).rsplit("}", 1)[-1]


def _length(value: Any, whole: float = 0.0, other: float = 0.0) -> float:
    found = _NUMBER.search(str(value or ""))
    if found is None:
        return other
    n = float(found.group())
    return n * whole / 100 if str(value).strip().endswith("%") else n


def _colour(value: str, urls: dict[str, str]) -> Colour | None:
    from PIL import ImageColor

    value = value.strip()
    ref = re.match(r"url\(\s*['\"]?#([^'\")]+)", value)
    if ref is not None:
        value = urls.get(ref[1], "#808080")
    if value.lower() in ("none", "transparent", ""):
        return None
    if value.lower() in ("currentcolor", "inherit", "context-stroke", "context-fill"):
        return (0, 0, 0)
    value = re.sub(r"\s*/\s*[\d.]+%?\s*\)$", ")", value)
    if value.lower().startswith(("rgb", "hsl")) and "," not in value:
        value = re.sub(r"(?<=[\d%])\s+(?=[\d.])", ",", value)
    rgba = re.fullmatch(r"(rgb|hsl)a\((.+),[^,]+\)", value, re.I)
    if rgba is not None:
        value = f"{rgba[1]}({rgba[2]})"
    try:
        rgb = ImageColor.getrgb(value)
    except ValueError:
        return (0, 0, 0)
    return rgb[0], rgb[1], rgb[2]


def _style(el: Any, classes: dict[str, dict[str, str]]) -> dict[str, str]:
    """What the element says about its own looks: its attributes, its classes, its style, the last one counts."""
    out = {k.rsplit("}", 1)[-1]: v for k, v in el.attrib.items()}
    out.update(classes.get(_name(el), {}))
    for c in out.get("class", "").split():
        out.update(classes.get("." + c, {}))
    out.update(_rules(out.get("style", "")))
    return out


def _rules(css: str) -> dict[str, str]:
    return {k.strip().lower(): v.replace("!important", "").strip() for k, _c, v in (r.partition(":") for r in css.split(";")) if v}


INHERITED = ("fill", "stroke", "stroke-width", "fill-rule", "font-size", "font-family", "text-anchor", "visibility")


def _outline(el: Any, have: dict[str, str], box: tuple[float, float, float, float]) -> tuple[list[list[Point]], list[bool]]:
    _l, _t, w, h = box

    def num(key: str, whole: float = 0.0, other: float = 0.0) -> float:
        return _length(have.get(key), whole, other)

    name = _name(el)
    if name == "path":
        return path(have.get("d", ""))
    if name in ("circle", "ellipse"):
        rx, ry = (num("r", w), num("r", w)) if name == "circle" else (num("rx", w), num("ry", h))
        return ([_ring(num("cx", w), num("cy", h), rx, ry)], [True]) if rx > 0 and ry > 0 else ([], [])
    if name == "line":
        return [[(num("x1", w), num("y1", h)), (num("x2", w), num("y2", h))]], [False]
    if name in ("polyline", "polygon"):
        v = [float(x) for x in _NUMBER.findall(have.get("points", ""))]
        row = list(zip(v[::2], v[1::2]))
        if len(row) < 2:
            return [], []
        if name == "polygon" and row[0] != row[-1]:
            row.append(row[0])
        return [row], [row[0] == row[-1]]
    if name == "rect":
        x, y, a, b = num("x", w), num("y", h), num("width", w), num("height", h)
        if a <= 0 or b <= 0:
            return [], []
        rx, ry = num("rx", w, num("ry", h)), num("ry", h, num("rx", w))
        rx, ry = min(rx, a / 2), min(ry, b / 2)
        if rx <= 0 or ry <= 0:
            return [[(x, y), (x + a, y), (x + a, y + b), (x, y + b), (x, y)]], [True]
        r = f"A{rx} {ry} 0 0 1"
        return path(f"M{x + rx} {y}H{x + a - rx}{r} {x + a} {y + ry}V{y + b - ry}{r} {x + a - rx} {y + b}"
                    f"H{x + rx}{r} {x} {y + b - ry}V{y + ry}{r} {x + rx} {y}Z")
    return [], []


def _root(text: str) -> Any:
    """The drawing as a tree. A model's SVG may be cut off at its end, come in a code fence or without its first line."""
    text = re.sub(r"<\?xml.*?\?>|<!DOCTYPE[^>]*>|<!--.*?-->|```\w*", "", text, flags=re.S).strip()
    if "<!" in text:  # entities have no place in a drawing
        raise BadSvg("the SVG has declarations in it; give only the shapes")
    text = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", text)
    text = re.sub(r"\b(?:xlink|sodipodi|inkscape):", "", text)
    if "<svg" not in text:
        text = f"<svg>{text}</svg>"
    text = text[text.index("<svg"):]
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError as e:
        why = str(e)
    parser = ElementTree.XMLPullParser(["start"])
    try:  # what stands before the place where it breaks off
        parser.feed(text[:text.rindex(">") + 1])
        root = next(iter(parser.read_events()))[1]
    except (ElementTree.ParseError, StopIteration, ValueError):
        root = None
    if root is None or not len(root):
        found = re.findall(r"<(?:path|circle|ellipse|rect|line|polyline|polygon)\b[^<>]*?/?>", text)
        head = re.match(r"<svg[^<>]*>", text)
        rows = [r if r.endswith("/>") else r[:-1] + "/>" for r in found]
        try:
            root = ElementTree.fromstring(f"{head[0] if head else '<svg>'}{''.join(rows)}</svg>")
        except ElementTree.ParseError:
            raise BadSvg(f"the SVG can't be read: {why}") from None
    return root


def read(text: str) -> Drawing:
    """The shapes in the order they lie on each other, all in the units of the viewBox. BadSvg when there is nothing to draw."""
    if len(text) > MAX_CHARS:
        raise BadSvg(f"the SVG is longer than {MAX_CHARS} characters; draw it with fewer shapes")
    root = _root(text)
    classes: dict[str, dict[str, str]] = {}
    urls: dict[str, str] = {}
    for el in root.iter():
        if _name(el) == "style":
            for names, css in re.findall(r"([^{}]+)\{([^}]*)\}", el.text or ""):
                for n in names.split(","):
                    classes.setdefault(n.strip(), {}).update(_rules(css))
        elif _name(el) in ("linearGradient", "radialGradient"):
            stop = next((s for s in el.iter() if _name(s) == "stop"), None)
            if stop is not None and el.get("id"):
                urls[el.get("id")] = _style(stop, {}).get("stop-color", "#808080")
    view = [float(x) for x in _NUMBER.findall(root.get("viewBox") or "")]
    if len(view) != 4 or view[2] <= 0 or view[3] <= 0:
        view = [0.0, 0.0, _length(root.get("width")), _length(root.get("height"))]
        if "%" in f"{root.get('width')}{root.get('height')}":
            view[2] = view[3] = 0.0
    box = (view[0], view[1], view[2], view[3])
    shapes: list[Shape] = []

    def walk(el: Any, above: dict[str, str], m: Matrix) -> None:
        name = _name(el)
        if name in _SKIPPED or len(shapes) >= MAX_SHAPES:
            return
        own = _style(el, classes)
        if own.get("display") == "none" or own.get("opacity") in ("0", "0.0"):
            return
        look = {**above, **{k: own[k] for k in INHERITED if k in own}}
        m = _times(m, _transform(own.get("transform", "")))
        if name in ("svg", "g", "a", "switch"):
            for child in el:
                walk(child, look, m)
            return
        if look.get("visibility") == "hidden":
            return
        scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0
        shape = Shape(fill=_colour(look.get("fill", "black"), urls), stroke=_colour(look.get("stroke", "none"), urls),
                      width=_length(look.get("stroke-width")) * scale, even_odd=look.get("fill-rule") == "evenodd")
        if own.get("fill-opacity") in ("0", "0.0"):
            shape.fill = None
        if name == "text":
            shape.text = " ".join("".join(el.itertext()).split())
            shape.size = _length(look.get("font-size"), other=16.0) * scale
            shape.hand = bool(re.search(r"cursive|script|hand|comic|brush|segoe print", look.get("font-family", ""), re.I))
            shape.turn = math.degrees(math.atan2(m[1], m[0]))
            shape.fill, shape.stroke = None, shape.fill or shape.stroke or (0, 0, 0)
            anchor = look.get("text-anchor", "start")
            shape.lines = [[_at(m, (_length(own.get("x")), _length(own.get("y"))))]]
            shape.closed = [False]
            shape.width = {"middle": 0.5, "end": 1.0}.get(anchor, 0.0)  # how much of its length stands before the point
            if shape.text:
                shapes.append(shape)
            return
        lines, shape.closed = _outline(el, own, box)
        shape.lines = [[_at(m, p) for p in row] for row in lines]
        if name == "line":
            shape.fill = None
        if shape.lines and (shape.fill or shape.stroke):
            shapes.append(shape)

    walk(root, {}, ONE)
    if not shapes:
        raise BadSvg("there is no shape in the SVG that a pen can draw")
    if box[2] <= 0 or box[3] <= 0:
        xs, ys = zip(*(p for s in shapes for row in s.lines for p in row))
        room = 0.04 * max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
        box = (min(xs) - room, min(ys) - room, max(xs) - min(xs) + 2 * room, max(ys) - min(ys) + 2 * room)
    return Drawing(box, shapes)
