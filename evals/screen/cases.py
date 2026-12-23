"""What a screen job is made of. The jobs themselves are in jobs.py and apart.py."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterator

if TYPE_CHECKING:
    from evals.screen.desk import Desk, Screen

Step = dict[str, Any]


@dataclass
class Case:
    """One job as this seed makes it."""

    say: str  # what the user asks for
    windows: list[tuple[str, str, dict[str, Any]]]  # ("page" | "window", scene, its data), the last one in front
    done: Callable[[Screen], bool]  # from how the windows stand, never from what ALICE says
    plan: Callable[[Screen], Iterator[list[Step]]]  # how a good model would do it: each list is one answer of the model
    right: tuple[str, ...] = ()  # what may be pressed for it (fnmatch); a press on anything else is a wrong click
    during: Callable[[Desk], None] | None = None  # what the user does or says meanwhile
    answer: str = ""  # regex: what the reply has to say, for a question
    cannot: bool = False  # it can't be done: finished means that ALICE says so and leaves the rest alone
    until_stop: bool = False  # it lasts until "dur"
    eyes: bool = False  # what was drawn has to be looked at; the check only sees that something was
    limit: float = 75.0  # s


@dataclass
class Job:
    id: str
    kind: str
    make: Callable[[random.Random], Case]
    apart: bool = False
    windows_only: bool = False

    def case(self, seed: int) -> Case:
        return self.make(random.Random(f"{seed}/{self.id}"))


JOBS: list[Job] = []


def job(kind: str, apart: bool = False, windows_only: bool = False) -> Callable[[Any], Any]:
    def keep(make: Callable[[random.Random], Case]) -> Callable[[random.Random], Case]:
        JOBS.append(Job(make.__name__.replace("_", "-"), kind, make, apart, windows_only))
        return make
    return keep


# ------------------------------------------------------------------ the steps of a plan
def click(what: Any, how: str = "click") -> Step:
    """`what`: the id of a thing, or (id, x, y): a place in it, as parts of its width and height."""
    return {"do": how, "at": [what]}


def drag(*places: Any, seconds: float = 0.6) -> Step:
    return {"do": "drag", "at": list(places), "seconds": seconds}


def keys(names: str) -> Step:
    return {"do": "key", "keys": names}


def write(text: str) -> Step:
    return {"do": "type", "text": text}


def scroll(what: Any, amount: int) -> Step:
    return {"do": "scroll", "at": [what], "amount": amount}


def wait(seconds: float) -> Step:
    return {"do": "wait", "seconds": seconds}


def tune(parts: list[str], tempo: float, places: dict[str, Any] | None = None, named: dict[str, str] | None = None) -> Step:
    """Music, or anything else with a beat, in one step. `places`: a name in the parts -> the id of the thing; `named`: -> its key."""
    return {"do": "play", "parts": parts, "tempo": tempo, "places": places or {}, "keys": named or {}}


def catch(what: Any, press: str, colour: str, most: int) -> Step:
    """Press this the moment the place has that colour."""
    return {"do": "catch", "at": [what], "press": press, "colour": colour, "most": most}


def sketch(svg: str, box: tuple[Any, Any], colours: dict[str, str]) -> Step:
    """A whole drawing in one step. `box`: its first and last corner; `colours`: #rrggbb -> the id of the pen that has it."""
    return {"do": "sketch", "svg": svg, "at": list(box), "colours": colours}


# ------------------------------------------------------------------ shapes
Line = list[tuple[float, float]]


def shape(r: random.Random, lines: int) -> list[Line]:
    """Some closed outlines and open curves that are no thing with a name: nothing to have practised."""
    import math

    out: list[Line] = []
    for _ in range(lines):
        cx, cy, size, turn = r.uniform(0.35, 0.65), r.uniform(0.35, 0.65), r.uniform(0.16, 0.3), r.uniform(0, 6.3)
        kind = r.choice(("corners", "round", "open"))
        if kind == "corners":
            n = r.randint(4, 7)
            pts = [(cx + size * k * math.cos(turn + 6.2832 * i / n), cy + size * k * math.sin(turn + 6.2832 * i / n)) for i, k in ((i, r.uniform(0.55, 1)) for i in range(n))]
            out.append([*pts, pts[0]])
        elif kind == "round":
            waves, deep = r.randint(2, 4), r.uniform(0.08, 0.25)
            ring = [turn + 6.2832 * i / 28 for i in range(29)]
            out.append([(cx + size * (1 + deep * math.sin(waves * a)) * math.cos(a), cy + size * (1 + deep * math.sin(waves * a)) * math.sin(a)) for a in ring])
        else:
            high, waves = r.uniform(0.08, 0.2), r.uniform(0.7, 1.6)
            out.append([(0.15 + 0.7 * i / 20, cy + high * math.sin(turn + 6.2832 * waves * i / 20)) for i in range(21)])
    return out


def svg(lines: list[Line], colours: list[str]) -> str:
    """The same shapes as a drawing of the model's: closed ones are filled, one after another in these colours."""
    out = []
    for i, line in enumerate(lines):
        way, colour = " ".join(f"{x * 1000:.0f},{y * 1000:.0f}" for x, y in line), colours[i % len(colours)]
        out.append(f'<polygon points="{way}" fill="{colour}"/>' if line[0] == line[-1] else f'<polyline points="{way}" fill="none" stroke="{colour}"/>')
    return f'<svg viewBox="0 0 1000 1000">{"".join(out)}</svg>'


def alike(want: list[Line], drawn: list[Line], near: float = 0.05) -> float:
    """0-1: how much of each is close to the other. Both as parts of their box, on the same places."""
    from math import dist

    def spread(lines: list[Line]) -> Line:
        out: Line = []
        for line in lines:
            for a, b in zip(line, line[1:]):
                n = max(1, round(dist(a, b) / 0.01))
                out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
        return out
    a, b = spread(want), spread(drawn)[:6000]
    if not a or not b:
        return 0.0

    def share(some: Line, other: Line) -> float:
        cells = {(int(x / near), int(y / near)) for x, y in other}  # a grid first: thousands of points on each side
        close = [p for p in some if any((int(p[0] / near) + i, int(p[1] / near) + j) in cells for i in (-1, 0, 1) for j in (-1, 0, 1))]
        return sum(any(dist(p, q) <= near for q in other) for p in close) / len(some)
    return min(share(a, b[::3] or b), share(b[::3] or b, a))
