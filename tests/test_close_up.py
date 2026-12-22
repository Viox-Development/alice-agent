"""The slower screen agent looks closer before it clicks something small (#1605): the close-up's points come back to the
right pixel on any monitor, it never clicks by itself, and the screen is looked at again before the click."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import random
import re

import pytest
from PIL import Image, ImageDraw

from alice.computer_agent import ComputerAgent, Screen, Shot
from alice.reflex import close_up
from alice.reflex.close_up import Region
from alice.tools import computer, imaging


class FixtureToolbar:
    """A window with a toolbar of small icons side by side that has no accessibility tree: they can only be seen."""

    ICON, GAP, TOP = 16, 4, 300

    def __init__(self, left: int, top: int, width: int, height: int, icons: int = 24):
        self.left, self.top, self.width, self.height, self.icons = left, top, width, height, icons
        self.first = width // 2 - icons * (self.ICON + self.GAP) // 2
        self.clicked: list[int | None] = []
        self.shift = 0  # the toolbar moved (a bar opened above it)
        self.grabs = 0

    def box(self, n: int) -> tuple[int, int, int, int]:
        x = self.left + self.first + n * (self.ICON + self.GAP)
        y = self.top + self.TOP + self.shift
        return x, y, x + self.ICON, y + self.ICON

    def image(self, region: dict[str, int]) -> Image.Image:
        img = Image.new("RGB", (region["width"], region["height"]), (240, 240, 240))
        d = ImageDraw.Draw(img)
        for n in range(self.icons):
            l, t, r, b = self.box(n)
            d.rectangle((l - region["left"], t - region["top"], r - region["left"] - 1, b - region["top"] - 1),
                        fill=(10 * n, 90, 250 - 10 * n))
        return img

    def click(self, x: int, y: int, **_kw) -> None:
        hit = [n for n in range(self.icons) if (b := self.box(n))[0] <= x < b[2] and b[1] <= y < b[3]]
        self.clicked.append(hit[0] if hit else None)


MONITORS = {"main": (0, 0, 1920, 1080), "left of it, 4K": (-3840, -200, 3840, 2160), "ultrawide": (0, 0, 3440, 1440)}


def show(monkeypatch, app: FixtureToolbar) -> Screen:
    class Sct:
        monitors = [{}, {"left": app.left, "top": app.top, "width": app.width, "height": app.height}]

        def grab(self, region):
            app.grabs += 1
            img = app.image(region)
            return type("Raw", (), {"size": img.size, "bgra": img.convert("RGBA").tobytes("raw", "BGRA")})()

    @contextlib.contextmanager
    def capture():
        yield Sct()

    monkeypatch.setattr(imaging, "screen_capture", capture)
    monkeypatch.setattr(computer, "_pyautogui", lambda: app)
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)
    return Screen(None, monitor=1)


@pytest.fixture(params=list(MONITORS))
def app(request):
    return FixtureToolbar(*MONITORS[request.param])


def at(region: Region, x: float, y: float) -> list[float]:
    """The point of a pixel in a picture of the region, as a model gives it."""
    return [(y - region.top) / region.height * 1000, (x - region.left) / region.width * 1000]


# ------------------------------------------------------------- the one place that turns points into pixels


@pytest.mark.parametrize("name", list(MONITORS))
def test_points_of_a_close_up_come_back_to_the_same_pixel(name):
    whole = Region(*MONITORS[name])
    rng = random.Random(1605)
    for _ in range(200):
        x, y = rng.randrange(whole.left, whole.left + whole.width), rng.randrange(whole.top, whole.top + whole.height)
        part = whole.part(*at(whole, x, y), size=rng.choice([80, 250, 500]))
        assert part.holds(x, y)
        assert whole.holds(part.left, part.top) and whole.holds(part.left + part.width - 1, part.top + part.height - 1)
        px, py = part.point(*at(part, x, y))
        assert abs(px - x) <= 1 and abs(py - y) <= 1


def test_a_close_up_has_a_smallest_and_a_largest_size_and_points_stay_inside():
    whole = Region(0, 0, 1000, 1000)
    assert whole.part(500, 500, 1).width == close_up.SIZE_MIN and whole.part(500, 500, 9000).width == close_up.SIZE_MAX
    part = whole.part(0, 1000)
    assert (part.left, part.top) == (750, 0)
    assert part.point(99999, -5) == (750, 250)


# ------------------------------------------------------------- fewer wrong clicks on small icons


class Eye:
    """A model whose aim is a little off, by a share of the picture's width, as vision models are: the same error is
    far fewer pixels in a close-up."""

    OFF = 5.0  # thousandths of the picture

    def __init__(self, app: FixtureToolbar, target: int, zooms: bool, seed: int):
        self.app, self.target, self.zooms = app, target, zooms
        self.rng = random.Random(seed)
        self.texts: list[str] = []
        self.region = Region(app.left, app.top, app.width, app.height)
        self.sizes: list[tuple[int, int]] = []

    def __call__(self, messages):
        text, image = messages[1]["content"]
        self.texts.append(text["text"])
        url = image["image_url"]["url"]
        self.sizes.append(Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).size)
        if self.app.clicked:
            return '{"action": "done", "summary": "tamam"}'
        l, t, r, b = self.app.box(self.target)
        close = "CLOSE-UP YOU ASKED FOR" in text["text"]
        view = self.part if close else self.region
        y, x = at(view, (l + r) / 2, (t + b) / 2)
        y, x = y + self.rng.uniform(-self.OFF, self.OFF), x + self.rng.uniform(-self.OFF, self.OFF)
        if self.zooms and not close:
            self.part = self.region.part(y, x, 150)
            return json.dumps({"action": "zoom", "point": [y, x], "size": 150})
        return json.dumps({"action": "click", "point": [y, x]})


def wrong_clicks(monkeypatch, where, zooms: bool, runs: int = 24) -> int:
    wrong = 0
    for n in range(runs):
        app = FixtureToolbar(*MONITORS[where])
        agent = ComputerAgent(show(monkeypatch, app), Eye(app, n % app.icons, zooms, seed=n), settle=0, learn=False)
        assert agent.run("simgeye tıkla").status == "done"
        wrong += app.clicked != [n % app.icons]
    return wrong


@pytest.mark.parametrize("where", list(MONITORS))
def test_small_icons_side_by_side_are_hit_from_a_close_up(monkeypatch, where):
    monkeypatch.setattr("alice.computer_agent.time.sleep", lambda s: None)
    without, with_it = wrong_clicks(monkeypatch, where, False), wrong_clicks(monkeypatch, where, True)
    assert with_it == 0 and without >= 4


# ------------------------------------------------------------- a look, not a click


def test_a_close_up_clicks_nothing_and_is_sharper(monkeypatch, app):
    screen = show(monkeypatch, app)
    eye = Eye(app, 3, True, 0)
    ComputerAgent(screen, eye, settle=0, learn=False).run("simgeye tıkla")
    assert len(app.clicked) == 1  # by the click that followed, not by the look
    assert eye.sizes[1][0] / eye.part.width >= 1.5 > eye.sizes[0][0] / app.width


def test_the_screen_is_looked_at_again_before_the_click(monkeypatch, app):
    screen = show(monkeypatch, app)
    whole = Region(app.left, app.top, app.width, app.height)
    l, t, r, b = app.box(5)
    spot = ((l + r) / 2, (t + b) / 2)
    close = screen.close_up({"point": at(whole, *spot)}, Shot("", *place_of(app)))
    app.shift = 60  # a bar opened above it
    with pytest.raises(ValueError, match="changed there after the close-up"):
        screen.act({"action": "click", "point": at(close.region, *spot)}, close)
    assert app.clicked == []
    app.shift = 0
    screen.act({"action": "click", "point": at(close.region, *spot)}, close)
    assert app.clicked == [5]


def place_of(app):
    return app.left, app.top, app.width, app.height


def test_something_moving_elsewhere_in_the_close_up_does_not_matter():
    region = Region(0, 0, 400, 300)
    before = Image.new("RGB", (400, 300), "white")
    now = before.copy()
    ImageDraw.Draw(now).rectangle((300, 200, 380, 280), fill="black")
    assert close_up.same_spot(before, now, region, 100, 100)
    assert not close_up.same_spot(before, now, region, 340, 240)
    twice = (before.resize((800, 600)), now.resize((800, 600)))  # macOS: two pixels for a point
    assert close_up.same_spot(*twice, region, 100, 100) and not close_up.same_spot(*twice, region, 340, 240)


def test_only_a_few_close_ups_per_job(monkeypatch, app):
    screen = show(monkeypatch, app)
    texts = []

    def ask(messages):
        texts.append(messages[1]["content"][0]["text"])
        return '{"action": "zoom", "point": [500, 500]}'

    res = ComputerAgent(screen, ask, settle=0, learn=False).run("simge", max_steps=4)
    assert res.status == "max_steps" and app.clicked == []
    assert sum("CLOSE-UP YOU ASKED FOR" in t for t in texts) == ComputerAgent.CLOSE_UPS
    assert "no close-ups are left" in texts[-1]
    assert len(texts) == 4 + ComputerAgent.CLOSE_UPS  # a look is not one of the job's steps


def test_a_close_up_that_fails_goes_on_from_the_whole_screen(monkeypatch, app):
    screen = show(monkeypatch, app)
    monkeypatch.setattr(close_up, "capture", lambda region: 1 / 0)
    answers = iter(['{"action": "zoom", "point": [500, 500]}', '{"action": "done", "summary": "ok"}'])
    texts = []
    res = ComputerAgent(screen, lambda m: texts.append(m[1]["content"][0]["text"]) or next(answers), settle=0,
                        learn=False).run("x")
    assert res.status == "done" and "the close-up failed" in texts[1]


def test_after_a_close_up_only_typing_may_follow_the_click(monkeypatch, app):
    screen = show(monkeypatch, app)
    typed = []
    monkeypatch.setattr(computer, "type_text", lambda t, interval=0: typed.append(t))
    answers = iter(['{"action": "zoom", "point": [500, 500]}',
                    '{"actions": [{"action": "click", "point": [500, 500]}, {"action": "click", "point": [1, 1]}, '
                    '{"action": "type", "text": "a"}]}', '{"action": "done", "summary": "ok"}'])
    ComputerAgent(screen, lambda m: next(answers), settle=0, learn=False).run("x")
    assert len(app.clicked) == 1 and typed == ["a"]


def test_elements_keep_their_numbers_in_the_close_up(monkeypatch, app):
    screen = show(monkeypatch, app)
    inside, outside = app.box(5)[:2], (app.left + 5, app.top + app.height - 5)
    shot = Shot("", *place_of(app), [{"id": 7, "center": inside}, {"id": 8, "center": outside}])
    close = screen.close_up({"point": at(shot.region, *inside)}, shot)
    assert [e["id"] for e in close.elements] == [7] and Screen.point({"id": 7}, close) == inside


def test_every_close_up_goes_through_the_guarded_capture():
    """Excluded apps are black because alice.tools.imaging.screen_capture paints them; nothing here goes round it."""
    import inspect

    source = inspect.getsource(close_up)
    assert "imaging import screen_capture" in source and not re.search(r"import mss|mss\.", source)


def test_an_excluded_app_is_black_in_a_part_of_the_screen(monkeypatch):
    from types import SimpleNamespace

    from alice.safety import privacy

    raw = SimpleNamespace(size=(1, 1))
    monkeypatch.setattr(privacy, "guard_shot", lambda shot: ("masked", shot))
    grabbed = []
    inner = SimpleNamespace(grab=lambda region: grabbed.append(region) or raw)
    part = Region(-300, 40, 200, 100)
    out = privacy.GuardedCapture(inner).grab({"left": part.left, "top": part.top, "width": 200, "height": 100})
    assert out == ("masked", raw) and grabbed[0]["left"] == -300


# ------------------------------------------------------------- `look`, for the model that hears and sees by itself


def looker(monkeypatch, app, live: bool, tmp_path):
    from alice.tools.base import ToolContext
    from tests.conftest import make_config

    show(monkeypatch, app)
    monkeypatch.setattr(Screen, "_monitor", staticmethod(lambda sct: sct.monitors[1]))
    ctx = ToolContext(cwd=tmp_path, config=make_config({}))
    if live:
        ctx.state["close_looks"] = []
    return ctx


def test_look_gives_a_part_of_the_screen_and_clicks_nothing(monkeypatch, app, tmp_path):
    ctx = looker(monkeypatch, app, False, tmp_path)
    grabbed = []
    real = close_up.capture
    monkeypatch.setattr(close_up, "capture", lambda region: grabbed.append(region) or real(region))
    res = computer.Look().run(ctx, box=[200, 400, 400, 600])
    whole = Region(app.left, app.top, app.width, app.height)
    assert (grabbed[0].left, grabbed[0].top) == whole.point(200, 400)
    assert (grabbed[0].width, grabbed[0].height) == (round(app.width * 0.2), round(app.height * 0.2))
    assert len(res.images) == 1 and app.clicked == [] and computer.Look().risk_for({}) == "read"


def test_a_live_model_gets_the_picture_with_its_result_and_no_other_model_is_asked(monkeypatch, app, tmp_path):
    ctx = looker(monkeypatch, app, True, tmp_path)
    res = computer.Look().run(ctx, box=[200, 400, 400, 600])
    assert not res.images and len(ctx.state["close_looks"]) == 1


@pytest.mark.parametrize("box", [None, [1, 2, 3], [400, 400, 200, 600], [0, 0, 5000, 5000], ["a", 1, 2, 3]])
def test_look_refuses_a_box_that_is_none(monkeypatch, app, tmp_path, box):
    from alice.tools.base import ToolError

    with pytest.raises(ToolError):
        computer.Look().run(looker(monkeypatch, app, False, tmp_path), box=box)


def test_a_tiny_box_is_widened():
    part = Region(0, 0, 1000, 1000).within(500, 500, 501, 502)
    assert part.width >= close_up.SIZE_MIN and part.height >= close_up.SIZE_MIN and part.holds(501, 500)
