"""Whole pictures (alice/tools/sketch.py): what a model writes as an SVG ends up on the canvas of whatever app is open.
The app here is a small paint program in memory; scripts/sketch_check.py does it in real ones."""

from __future__ import annotations

import math
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops, ImageDraw

from alice.modes import dry_run, drive, step_confirm
from alice.reflex import close_up
from alice.reflex.close_up import Region
from alice.safety.killswitch import global_kill_switch
from alice.tools import computer, hands, lettering, pace, penplan, sketch, svg
from alice.tools.base import COMPUTER, ToolContext, ToolError
from tests.conftest import make_config

WHITE, BLACK, RED, BLUE, GREEN = (255, 255, 255), (0, 0, 0), (237, 28, 36), (0, 162, 232), (34, 177, 76)
SCREEN = Region(0, 0, 1200, 400)  # three times as wide as high
CANVAS = (100, 80, 700, 380)
PALETTE = {BLACK: (300, 20), RED: (330, 20), BLUE: (360, 20), GREEN: (390, 20), WHITE: (420, 20)}
TOOLS = {"pen": (120, 20), "rubber": (160, 20), "bucket": (200, 20)}


class Paint:
    """pyautogui and the screen in one."""

    class FailSafeException(Exception):
        pass

    def __init__(self):
        self.tool, self.colour, self.width = "pen", BLACK, 3
        self.sheet = Image.new("RGB", (CANVAS[2] - CANVAS[0], CANVAS[3] - CANVAS[1]), WHITE)
        self.undo: list = []
        self.at, self.down = (600, 200), False
        self.lines = self.clicks = 0
        self.on_line = lambda: None
        self.front = 7  # the one in front
        self.gaps = False  # an app whose bucket gets through every line
        self.frame = self.hover = 0.0  # s between two looks at the pointer; s it must be over a colour before the click
        self.looked = self.came = 0.0
        self.gappy = False  # a chalk

    def screen(self, r: Region) -> Image.Image:
        out = Image.new("RGB", (SCREEN.width, SCREEN.height), (214, 219, 230))
        d = ImageDraw.Draw(out)
        for colour, (x, y) in PALETTE.items():
            d.rectangle((x - 8, y - 8, x + 8, y + 8), fill=colour, outline=(90, 90, 90))
        out.paste(self.sheet, CANVAS[:2])
        return out.crop((r.left, r.top, r.left + r.width, r.top + r.height))

    def _in(self, p):
        return p[0] - CANVAS[0], p[1] - CANVAS[1]

    def _dab(self, a, b):
        d = ImageDraw.Draw(self.sheet)
        colour, w = (self.colour, self.width) if self.tool == "pen" else (WHITE, 14)
        d.line([self._in(a), self._in(b)], fill=colour, width=w)
        for p in (self._in(a), self._in(b)):
            d.ellipse((p[0] - w // 2, p[1] - w // 2, p[0] + w // 2, p[1] + w // 2), fill=colour)
        if self.gappy:
            for y in range(0, self.sheet.height, 5):
                d.line([(0, y), (self.sheet.width, y)], fill=WHITE)

    def _press(self, x, y):
        for name, (a, b) in TOOLS.items():
            if abs(x - a) < 12 and abs(y - b) < 12:
                self.tool = name
        for colour, (a, b) in PALETTE.items():
            if abs(x - a) < 9 and abs(y - b) < 9 and time.monotonic() - self.came >= self.hover:
                self.colour = colour
        if CANVAS[0] <= x < CANVAS[2] and CANVAS[1] <= y < CANVAS[3]:
            self.undo.append(self.sheet.copy())
            if self.tool == "bucket":
                if self.gaps:
                    self.sheet.paste(self.colour, (0, 0, *self.sheet.size))
                else:
                    ImageDraw.floodfill(self.sheet, self._in((x, y)), self.colour)

    def moveTo(self, x, y, _pause=True):
        if self.at != (x, y):
            self.at, self.came = (x, y), time.monotonic()

    def mouseDown(self, button="left", _pause=True):
        self.down, self.lines, self.looked = True, self.lines + 1, time.monotonic()
        self.drawn = self.at
        self._press(*self.at)
        self.on_line()

    def dragTo(self, x, y, button="left", mouseDownUp=True, _pause=True):
        if self.frame and time.monotonic() - self.looked >= self.frame:  # where it was until now, on the last of the points
            self._to(self.at)
        elif not self.frame:
            self._to((x, y))
        self.at = (x, y)

    def _to(self, p):
        self.looked = time.monotonic()
        if self.tool != "bucket":
            self._dab(self.drawn, p)
        self.drawn = p

    def mouseUp(self, button="left", _pause=True):
        if self.frame and self.drawn != self.at:
            self._to(self.at)
        self.down = False

    def click(self, x, y, clicks=1, button="left", interval=0.0, _pause=True):
        self.clicks += 1
        self.at = (x, y)
        self._press(x, y)

    def position(self):
        return self.at


@pytest.fixture
def app(monkeypatch, tmp_path):
    pg = Paint()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: False)
    monkeypatch.setattr(computer, "mouse_position", lambda: pg.at)
    monkeypatch.setattr(sketch, "pictured", lambda ctx: (SCREEN, 1))
    monkeypatch.setattr(close_up, "capture", pg.screen)
    monkeypatch.setattr(hands, "under", lambda x, y: ("", ""))
    monkeypatch.setattr(sketch, "front", lambda ctx: pg.front)
    monkeypatch.setattr(hands.sys, "platform", "linux")

    def key(ctx, k, s):
        assert k == "ctrl+z"
        if pg.undo:
            pg.sheet = pg.undo.pop()
    monkeypatch.setattr(hands, "_key", key)
    monkeypatch.setattr(drive, "_alices_window", lambda at=None: None)
    for name, value in (("HOVER", 0.0), ("GRIP", 0.0), ("APPEARS", 0.1), ("FILLS", 0.1), ("BEHIND", 1.5)):
        monkeypatch.setattr(sketch, name, value)
    monkeypatch.setattr(pace, "ELSEWHERE", tuple(pace.Pace(s) for s in (0.0, 0.004, 0.015, 0.03)))
    monkeypatch.setattr(sketch, "LEARNED", {})
    monkeypatch.setattr(pace.sys, "platform", "linux")
    global_kill_switch.reset()
    drive.monitor.reset()
    agent = SimpleNamespace(cancel=threading.Event(), ui=None)
    ctx = ToolContext(cwd=tmp_path, config=make_config({}), state={"agent": agent})
    yield SimpleNamespace(pg=pg, ctx=ctx, agent=agent)
    global_kill_switch.reset()


def spot(p):
    return [p[1] / SCREEN.height * 1000, p[0] / SCREEN.width * 1000]


BOX = [*spot(CANVAS[:2]), *spot(CANVAS[2:])]


def draw(app, shapes, view="0 0 200 100", **more):
    args = {"box": BOX, "pen": {"at": spot(TOOLS["pen"])}, "bucket": {"at": spot(TOOLS["bucket"])},
            "colours": [{"colour": "#%02x%02x%02x" % c, "at": spot(p)} for c, p in PALETTE.items()], **more}
    return sketch.Sketch().run(app.ctx, svg=f'<svg viewBox="{view}">{shapes}</svg>', **{k: v for k, v in args.items() if v is not None})


def share(app, colour):
    """How much of the canvas has this colour, and the box round it."""
    mask = ImageChops.difference(app.pg.sheet, Image.new("RGB", app.pg.sheet.size, colour)).convert("L").point([255] + [0] * 255)
    return mask.histogram()[255] / (mask.width * mask.height), mask.getbbox()


# ------------------------------------------------------------- reading what the model writes


def test_every_command_of_a_path():
    lines, closed = svg.path("M0 0 10 0 h10 V10 l-5 5 C5 15 5 10 0 10 S-5 5 0 5 Q5 0 0 0 T0 -5 a5 5 0 0110 0 z m30 0 l1 1")
    assert closed == [True, False]
    assert lines[0][:5] == [(0, 0), (10, 0), (20, 0), (20, 10), (15, 15)] and lines[0][-1] == (0, 0)
    assert lines[1] == [(30, 0), (31, 1)]
    assert min(y for _x, y in lines[0]) == pytest.approx(-10, abs=0.1)  # the top of the arc whose flags stand without a space


@pytest.mark.parametrize("flags, middle", [("0 0 1", (0, -10)), ("0 0 0", (0, 10))])
def test_an_arc_goes_round_the_right_way(flags, middle):
    row = svg.path(f"M-10 0 A10 10 {flags} 10 0")[0][0]
    assert all(math.hypot(*p) == pytest.approx(10) for p in row)
    assert min(math.dist(p, middle) for p in row) < 0.6


def test_groups_styles_and_transforms():
    d = svg.read("""<svg viewBox="0 0 10 10"><style>.a{fill:#f00}</style><defs><linearGradient id="g"><stop stop-color="lime"/></linearGradient></defs>
        <g transform="translate(5 5) scale(2)" stroke="blue" fill="none"><rect class="a" width="1" height="1"/><circle r="1" fill="url(#g)"/>
        <path d="M0 0L1 0" style="stroke:rgb(1 2 3);stroke-width:2"/></g><rect width="3" height="3" display="none"/></svg>""")
    a, b, c = d.shapes
    assert a.fill == (255, 0, 0) and a.stroke == (0, 0, 255) and a.lines[0][2] == (7, 7)
    assert b.fill == (0, 255, 0)
    assert c.stroke == (1, 2, 3) and c.width == 4 and c.fill is None


@pytest.mark.parametrize("text", [
    '```svg\n<svg viewBox="0 0 9 9"><circle cx="4" cy="4" r="3"/><path d="M0 0 L5',  # broken off
    '<circle cx="4" cy="4" r="3"/>',  # no first line
    '<?xml version="1.0"?><!-- a & b --><svg xmlns="http://www.w3.org/2000/svg"><circle cx="4" cy="4" r="3" xlink:x="1"/></svg>',
    '<svg><g><circle cx="4" cy="4" r="3"></g></svg>',  # never closed
])
def test_a_careless_svg_is_still_a_drawing(text):
    d = svg.read(text)
    assert d.shapes[0].closed == [True] and d.box[2] > 0


@pytest.mark.parametrize("text", ["", "a cat", "<svg></svg>", '<svg><image href="x"/></svg>', '<!DOCTYPE x [<!ENTITY a "b">]><svg><!ENTITY></svg>'])
def test_what_is_no_drawing_is_refused(app, text):
    with pytest.raises(ToolError, match="svg"):
        sketch.Sketch().run(app.ctx, svg=text, box=BOX)
    assert not app.pg.lines


# ------------------------------------------------------------- on the canvas


def test_a_circle_stays_a_circle_on_a_wide_screen(app):
    res = draw(app, '<circle cx="100" cy="50" r="40" fill="#e02020"/>')
    assert res.text.startswith("done: drew 1 lines and filled 1 areas") and res.images
    _much, box = share(app, RED)
    assert (box[2] - box[0]) == pytest.approx(box[3] - box[1], abs=4) and box[3] - box[1] > 200


def test_what_lies_behind_is_not_drawn_through(app):
    draw(app, '<rect x="20" y="30" width="160" height="40" fill="#0af" stroke="black"/><circle cx="100" cy="50" r="35" fill="#22b14c" stroke="black"/>')
    sheet = app.pg.sheet
    mid = sheet.width // 2, sheet.height // 2
    assert {sheet.getpixel((mid[0] + dx, mid[1] + dy)) for dx in range(-80, 81, 4) for dy in range(-60, 61, 2)
            if math.hypot(dx, dy) < 85} == {GREEN}
    assert share(app, BLUE)[0] > 0.05


def test_white_on_a_colour_keeps_the_bucket_out(app):
    draw(app, '<rect width="200" height="100" fill="#00a2e8"/><circle cx="100" cy="50" r="30" fill="white"/>'
              '<path d="M20 20 H60" stroke="white" fill="none"/>')
    sheet = app.pg.sheet
    assert sheet.getpixel((sheet.width // 2, sheet.height // 2)) == WHITE
    assert share(app, BLUE)[0] > 0.6
    assert app.pg.tool == "pen"  # the next line is a line again


def test_a_hole_and_a_shape_that_goes_beyond_the_edge(app):
    draw(app, '<path fill-rule="evenodd" d="M-50 10 H120 V90 H-50Z M60 30 H100 V70 H60Z" fill="#ed1c24"/>')
    sheet = app.pg.sheet
    x0, k = 8, (sheet.height - 16) / 100  # about: some room is left on each side
    assert sheet.getpixel((round(sheet.width / 2 + (80 - 100) * k), round(x0 + 50 * k))) == WHITE
    assert sheet.getpixel((round(sheet.width / 2 + (30 - 100) * k), round(x0 + 50 * k))) == RED
    assert 0.2 < share(app, RED)[0] < 0.45  # it did not run out at the edge


def test_without_a_bucket_the_pen_fills(app):
    res = draw(app, '<circle cx="100" cy="50" r="12" fill="#ed1c24" stroke="black"/>', bucket=None)
    assert "filled" not in res.text and app.pg.tool == "pen"
    sheet = app.pg.sheet
    assert sheet.getpixel((sheet.width // 2, sheet.height // 2)) == RED


def test_what_stands_on_something_the_pen_fills_is_drawn_after_it(app):
    """A black arrowhead made black the first colour, and the words went under the blue of their box."""
    draw(app, '<path d="M5 5 L15 5 L10 15Z"/><rect x="40" y="20" width="120" height="60" fill="#00a2e8"/><path d="M60 50 H140" stroke="black"/>',
         bucket=None)
    sheet = app.pg.sheet
    assert sheet.getpixel((sheet.width // 2, sheet.height // 2)) == BLACK and share(app, BLUE)[0] > 0.1


def test_a_pen_that_leaves_gaps_does_not_make_it_slow(app, monkeypatch):
    monkeypatch.setattr(pace, "ELSEWHERE", (pace.Pace(0.001), pace.Pace(0.0015), pace.Pace(0.04), pace.Pace(0.06), pace.Pace(0.08)))
    app.pg.gappy = True
    draw(app, "".join(f'<circle cx="{25 + 30 * i}" cy="50" r="12" stroke="black" fill="none"/>' for i in range(6)))
    assert app.pg.lines < 16 and app.ctx.state["sketch"].at <= 1  # tried slower, then no more


def test_colours_the_app_does_not_have(app):
    res = draw(app, '<circle cx="100" cy="50" r="40" fill="#fff200" stroke="black"/>',
               colours=[{"colour": "#000000", "at": spot(PALETTE[BLACK])}])
    assert "Not filled" in res.text and "#fff200" in res.text and share(app, BLACK)[0] < 0.1


def test_nothing_but_a_pen(app):
    """No colours, no places: all in the colour that is chosen."""
    app.pg.colour = GREEN
    res = draw(app, '<circle cx="100" cy="50" r="40" fill="none" stroke="red"/>', colours=None, pen=None, bucket=None)
    assert res.text.startswith("done:") and not app.pg.clicks and share(app, GREEN)[0] > 0.005


@pytest.mark.parametrize("turn", [0, 90])
def test_words_are_written_in_single_lines(turn):
    lines = lettering.write(svg.Shape(lines=[[(100, 100)]], text="Işık ğü", size=40, turn=turn, width=0.5), 1.0)
    xs, ys = zip(*(p for row in lines for p in row))
    long, high = (xs, ys) if not turn else (ys, xs)
    assert max(long) - min(long) > 2 * (max(high) - min(high))
    assert (max(long) + min(long)) / 2 == pytest.approx(100, abs=6)  # centred
    assert len(lines) < 30


def test_a_broad_line_is_as_broad_as_it_should_be(app):
    draw(app, '<path d="M20 50 H180" stroke="#ed1c24" stroke-width="12" fill="none"/>')
    _much, box = share(app, RED)
    k = (box[2] - box[0]) / 160
    assert box[3] - box[1] == pytest.approx(12 * k, abs=5)


# ------------------------------------------------------------- when something is not as it was said


def test_a_rubber_is_noticed_before_anything_else_is_drawn(app):
    app.pg.tool = "rubber"
    with pytest.raises(ToolError, match="left nothing"):
        draw(app, '<circle cx="100" cy="50" r="40"/><circle cx="100" cy="50" r="20"/>', pen=None, bucket=None)
    assert app.pg.lines == 3  # the same line again, slowly, and a click on the colour before it


def test_an_app_that_stands_still_at_first_is_waited_for(app, monkeypatch):
    """A page that was just opened showed nothing for two seconds, and the drawing was given up while its line was on the way."""
    empty, drawn = app.pg.sheet.copy(), []

    def late(region):
        if app.pg.lines and not drawn:
            drawn.append(time.monotonic())
        if drawn and time.monotonic() - drawn[0] < 1.3:
            now, app.pg.sheet = app.pg.sheet, empty
            try:
                return app.pg.screen(region)
            finally:
                app.pg.sheet = now
        return app.pg.screen(region)
    monkeypatch.setattr(close_up, "capture", late)
    res = draw(app, '<circle cx="100" cy="50" r="40" stroke="black" fill="none"/><circle cx="100" cy="50" r="20" stroke="black" fill="none"/>')
    assert "NOT" not in res.text.split("RESULT")[0]


def test_a_bucket_where_the_pen_should_be_is_undone(app):
    app.pg.tool = "bucket"
    with pytest.raises(ToolError, match="not a pen"):
        draw(app, '<circle cx="100" cy="50" r="40" stroke="black" fill="none"/>', pen=None, bucket=None)
    assert share(app, WHITE)[0] == 1.0


def test_a_colour_is_found_beside_the_place_and_refused_when_it_is_not_there(app):
    x, y = PALETTE[RED]
    draw(app, '<circle cx="100" cy="50" r="40" fill="red"/>', colours=[{"colour": "#ee2020", "at": spot((x + 14, y + 9))}])
    assert share(app, RED)[0] > 0.2
    before = app.pg.lines
    with pytest.raises(ToolError, match="is not at the place"):
        draw(app, '<circle cx="100" cy="50" r="40" fill="red"/>', colours=[{"colour": "#ff0000", "at": spot((900, 200))}])
    assert app.pg.lines == before


def test_a_bucket_that_runs_over_is_taken_back(app):
    app.pg.gaps = True
    res = draw(app, '<circle cx="60" cy="50" r="30" fill="#ed1c24"/>')
    assert res.text.startswith("done:")
    assert 0.05 < share(app, RED)[0] < 0.3  # with the pen instead, and only there


@pytest.mark.parametrize("args, says", [
    ({"box": [100, 100]}, "box is"), ({"box": [500, 500, 505, 505]}, "box is"), ({"pen": {"at": [1]}}, "pen: give its place"),
    ({"colours": [{"colour": "reddish", "at": [1, 1]}]}, "colours: each one"), ({"box": [0, 0, 1000, 1000]}, "over the colours"),
])
def test_places_that_make_no_sense(app, args, says):
    with pytest.raises(ToolError, match=says):
        draw(app, '<circle cx="50" cy="50" r="40"/>', **args)
    assert not app.pg.lines


def test_an_app_that_looks_seldom_still_gets_every_corner(app, monkeypatch):
    """Paint on a slow computer and every page in a browser: points that came faster than a frame were left out, and circles had
    five corners."""
    app.pg.frame = 0.012
    res = draw(app, '<circle cx="100" cy="50" r="40" fill="#ed1c24" stroke="black"/>')
    assert "NOT" not in res.text.split("RESULT")[0]
    much, box = share(app, RED)
    assert much / ((box[2] - box[0]) * (box[3] - box[1]) / (app.pg.sheet.width * app.pg.sheet.height)) == pytest.approx(math.pi / 4, abs=0.03)
    assert app.pg.lines < 30  # a busy computer may need another try, but it comes to an end


@pytest.mark.parametrize("seconds", [0.04, 0.0015])
def test_each_corner_gets_its_time_and_no_more(monkeypatch, seconds):
    """Not less after a hitch: on a busy Mac what one corner had lost was made up for on the next ones, and the app missed them
    (#1759). Not more where the clock is coarse: Windows' monotonic goes in steps of 16 ms."""
    now, at = [0.0], []

    def to(x, y, **_kw):
        at.append(now[0])
        if len(at) == 3:
            now[0] += 0.5
    monkeypatch.setattr(hands.time, "perf_counter", lambda: now[0])
    monkeypatch.setattr(hands.time, "monotonic", lambda: now[0] // 0.016 * 0.016)
    monkeypatch.setattr(hands.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    step = hands.Step("drag", [(i, 0) for i in range(12)], corners=pace.Pace(seconds))
    hands._visit(SimpleNamespace(cancelled=lambda: False), SimpleNamespace(dragTo=to), step, step.corners)
    gaps = [b - a for a, b in zip(at, at[1:])]
    assert len(at) == 11 and min(gaps) >= 0.99 * seconds and sorted(gaps)[-2] <= 1.1 * seconds


@pytest.fixture
def windows(app, monkeypatch):
    """The two things Windows can do: hand on every move, and tell when the screen was drawn."""
    app.pg.__name__, app.pg.failSafeCheck, app.pg.each = "pyautogui", lambda: None, 0
    app.pg.merges = False  # a browser: of all moves between two frames only the last one counts

    def every(x, y):
        app.pg.each += 1
        if not app.pg.merges:
            app.pg._to((x, y))
        app.pg.at = (x, y)

    def drag(x, y, **_kw):
        app.pg.at = (x, y)

    def frame():
        if app.pg.down:
            app.pg._to(app.pg.at)
    app.pg.dragTo, app.pg.frame = drag, 9.0
    monkeypatch.setattr(sketch, "WINDOWS", pace.WINDOWS)
    monkeypatch.setattr(sketch, "paces", lambda: pace.WINDOWS)
    monkeypatch.setattr(sketch, "next_frame", lambda: None)
    monkeypatch.setattr(pace, "every_move", every)
    monkeypatch.setattr(pace, "next_frame", frame)
    monkeypatch.setattr(sketch.Artist, "window", lambda self: 7)
    return app


def test_an_app_that_gets_every_move_is_not_waited_for(windows):
    res = draw(windows, '<circle cx="100" cy="50" r="40" fill="#ed1c24" stroke="black"/>')
    done = windows.ctx.state["sketch"]
    assert "NOT" not in res.text.split("RESULT")[0] and done.at == 0 and not any(done.again_for.values()) and windows.pg.each > 20


def test_a_page_gets_one_corner_for_each_frame_and_that_is_known_the_next_time(windows):
    """A browser takes one place of the pointer for each picture of the screen."""
    windows.pg.merges = True
    draw(windows, '<circle cx="100" cy="50" r="40" fill="#ed1c24" stroke="black"/>')
    much, box = share(windows, RED)
    assert much / ((box[2] - box[0]) * (box[3] - box[1]) / (windows.pg.sheet.width * windows.pg.sheet.height)) == pytest.approx(math.pi / 4, abs=0.03)
    assert windows.ctx.state["sketch"].at == 1 and windows.pg.lines < 6
    assert windows.ctx.state["sketch"].pen == pytest.approx(3, abs=0.8)  # not of the half line that went too fast: the hatching goes by it
    windows.pg.each = 0
    draw(windows, '<circle cx="50" cy="50" r="20" stroke="black" fill="none"/>')
    assert not windows.pg.each and not any(windows.ctx.state["sketch"].again_for.values())


def test_a_computer_that_was_busy_once_does_not_make_the_rest_slow(windows):
    def busy():
        windows.pg.merges = windows.pg.lines == 5
    windows.pg.on_line = busy
    draw(windows, "".join(f'<circle cx="{25 + 30 * i}" cy="50" r="12" stroke="black" fill="none"/>' for i in range(6)))
    done = windows.ctx.state["sketch"]
    assert done.again_for["shape"] and done.at == 0


def test_dur_ends_a_line_between_two_corners(windows, monkeypatch):
    windows.pg.merges = True
    sketch.LEARNED[7] = 1
    seen = []
    monkeypatch.setattr(pace, "next_frame", lambda: (seen.append(1), len(seen) == 5 and windows.agent.cancel.set()))
    with pytest.raises(ToolError, match="stopped"):
        draw(windows, '<circle cx="100" cy="50" r="40" stroke="black" fill="none"/>')
    assert len(seen) == 5 and not windows.pg.down


def test_a_colour_the_app_did_not_take_is_chosen_again(app, monkeypatch):
    """The ribbon of Paint takes a colour only when the pointer was over it for a moment: all was drawn in black."""
    monkeypatch.setattr(sketch, "HOVER_LONG", 0.06)
    app.pg.hover = 0.04
    draw(app, '<circle cx="50" cy="50" r="35" fill="#ed1c24"/><circle cx="150" cy="50" r="35" fill="#22b14c" stroke="black"/>')
    assert share(app, RED)[0] > 0.1 and share(app, GREEN)[0] > 0.1 and share(app, BLACK)[0] < 0.05


def test_a_colour_for_the_bucket_is_chosen_again_until_the_app_takes_it(app, monkeypatch):
    """The computer stood still while the lines were drawn, so the app took each colour at once and nothing was learned about
    how long the pointer must rest on one. The bucket has to try red more than twice: a red area stayed empty (#1784)."""
    monkeypatch.setattr(sketch, "HOVER_LONG", 0.06)
    app.pg.hover = 0.04
    press = app.pg._press

    def stalled(x, y):  # until the bucket is taken, a colour is taken whatever the pointer did before
        hover = app.pg.hover
        app.pg.hover = 0.0 if app.pg.tool != "bucket" else hover
        try:
            press(x, y)
        finally:
            app.pg.hover = hover
    monkeypatch.setattr(app.pg, "_press", stalled)
    draw(app, '<circle cx="50" cy="50" r="35" fill="#ed1c24"/><circle cx="150" cy="50" r="35" fill="#22b14c" stroke="black"/>')
    assert share(app, RED)[0] > 0.1 and share(app, GREEN)[0] > 0.1 and share(app, BLACK)[0] < 0.05


def test_a_first_line_that_can_not_be_seen_is_tried_once_more(app, monkeypatch):
    """Paint lost the click on black after a drawing that ended in white: white on white is nothing."""
    monkeypatch.setattr(sketch, "HOVER_LONG", 0.06)
    app.pg.colour, app.pg.hover = WHITE, 0.04
    draw(app, '<circle cx="100" cy="50" r="35" stroke="black" fill="none"/>')
    left, top, right, bottom = share(app, BLACK)[1]
    assert right - left > 150 and abs((right - left) - (bottom - top)) < 6  # the whole ring


def test_a_first_line_is_not_tried_for_ever(app, monkeypatch):
    app.pg.colour, app.pg.hover = WHITE, 99
    tried, step = [], sketch.Artist.step
    monkeypatch.setattr(sketch.Artist, "step", lambda self, line: tried.append(line) or step(self, line))
    with pytest.raises(ToolError, match="left nothing"):
        draw(app, '<circle cx="100" cy="50" r="35" stroke="black" fill="none"/>')
    assert len(tried) == 3


def test_an_app_that_was_still_loading_the_pen_gets_the_colour_in_the_end(app, monkeypatch):
    """Paint took a pencil's lines, then a brush, and lost the click on black twice: the longest rest was 0.08 s."""
    monkeypatch.setattr(sketch, "HOVER_LONG", 0.01)
    monkeypatch.setattr(sketch, "HOVER_BUSY", 0.12)
    app.pg.colour, app.pg.hover = WHITE, 0.08
    draw(app, '<circle cx="100" cy="50" r="35" stroke="black" fill="none"/>')
    left, _top, right, _bottom = share(app, BLACK)[1]
    assert right - left > 150


# ------------------------------------------------------------- the user decides


def test_dur_ends_it_in_the_middle(app):
    app.pg.on_line = lambda: app.pg.lines == 4 and app.agent.cancel.set()
    with pytest.raises(ToolError, match="stopped") as e:
        draw(app, "".join(f'<circle cx="{20 + 18 * i}" cy="50" r="8" stroke="black" fill="none"/>' for i in range(9)))
    assert app.pg.lines == 4 and not app.pg.down and "not finished" in str(e.value)


def test_instead_takes_the_last_one_back(app):
    draw(app, '<circle cx="50" cy="50" r="30" fill="#ed1c24" stroke="black"/><circle cx="50" cy="50" r="10" fill="#22b14c"/>')
    draw(app, '<circle cx="150" cy="50" r="30" fill="#00a2e8" stroke="black"/>', instead=True)
    assert not share(app, RED)[0] and not share(app, GREEN)[0] and share(app, BLUE)[0] > 0.05


def test_undo_is_not_pressed_in_another_window(app):
    draw(app, '<circle cx="50" cy="50" r="30" fill="#ed1c24" stroke="black"/>')
    app.pg.front, steps = 8, len(app.pg.undo)
    with pytest.raises(ToolError, match="another window"):
        draw(app, '<circle cx="150" cy="50" r="30" stroke="black"/>', instead=True)
    assert len(app.pg.undo) == steps


def test_a_preview_draws_nothing_and_a_question_is_asked_once(app, monkeypatch):
    from alice.modes.policy import set_mode

    set_mode(app.ctx, "dry_run")
    assert "DRY RUN" in draw(app, '<circle cx="50" cy="50" r="30"/>').text and not app.pg.lines and not app.pg.clicks
    set_mode(app.ctx, "drive")
    asked = []

    def gate(ctx, tool, verb, **details):
        if step_confirm._allowed.get():
            return None
        asked.append((tool, verb))
        return None if len(asked) == 1 else "skipped, not sent"
    monkeypatch.setattr(step_confirm, "gate", gate)
    assert draw(app, '<circle cx="50" cy="50" r="30"/><circle cx="150" cy="50" r="30"/>').text.startswith("done:")
    assert asked == [("sketch", "draw")]
    lines = app.pg.lines
    assert "not sent" in draw(app, '<circle cx="50" cy="50" r="30"/>').text and app.pg.lines == lines


def test_the_live_model_gets_it_and_its_picture():
    from alice.agent import Agent
    from alice.tools import builtin_tools
    from alice.tools.groups import TOOL_TO_GROUP
    from alice.voice.live import LiveSession
    from alice.voice.one_model import ONE_MODEL_PROMPT, TOOLS as LIVE, left_a_picture

    tool = next(t for t in builtin_tools() if t.name == "sketch")
    assert tool.risk_for({}) == COMPUTER and TOOL_TO_GROUP["sketch"] == "desktop" and "sketch" in LIVE and "sketch" in ONE_MODEL_PROMPT
    assert "sketch" in Agent.ASKS_ITSELF and "sketch" in dry_run.SELF_PREVIEWING
    assert left_a_picture("sketch", "done: drew 3 lines") and not left_a_picture("sketch", "NOT DONE: nothing was drawn")
    assert LiveSession.LONG_TOOLS["sketch"] > sketch.MAX_SECONDS and LiveSession.LONG_TOOLS["hands"] > hands.MAX_SECONDS


def test_the_plan_takes_no_more_time_for_each_shape_when_there_are_many():
    """On a large canvas. The seconds are the computer's; what must not happen is that each shape is held against every other."""
    def plan(n):
        shapes = "".join(f'<circle cx="{20 + 40 * (i % 10)}" cy="{30 + 60 * (i // 10)}" r="28" fill="#{i * 5:02x}80c0" stroke="black"/>' for i in range(n))
        began = time.process_time()
        made = penplan.make(svg.read(f'<svg viewBox="0 0 420 260">{shapes}</svg>'), 1600, 900, 3, WHITE, True, lambda c: c, lambda c: c)
        return len(made.areas), time.process_time() - began
    (few, short), (many, long) = plan(10), plan(40)
    assert few >= 10 and many >= 40 and long < 9 * short  # 4 times as many shapes take 3.4 times as long


def test_another_tool_at_the_place_of_the_pen_is_asked_about(app, monkeypatch):
    """The question went out as "Ask: (('Fırçalar', ...": the model could do nothing with it."""
    from alice.tools import pointed

    def settle_on(goal, x, y, on, edges=None, seen=()):
        if ("Fırçalar", "kursun kalem") not in seen:
            raise pointed.Ask(("Fırçalar", "kursun kalem"), "'Fırçalar' (RadioButton)")
        return x, y, "", False

    monkeypatch.setattr(pointed, "settle_on", settle_on)
    pen = {"name": "Kurşun Kalem", "at": spot(TOOLS["pen"])}
    with pytest.raises(ToolError, match="pen: NOT DONE.*'Fırçalar'"):
        draw(app, '<circle cx="100" cy="50" r="40"/>', pen=pen)
    assert draw(app, '<circle cx="100" cy="50" r="40"/>', pen=pen).text.startswith("done:")
