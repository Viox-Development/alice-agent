"""ALICE shows the thing that was meant (alice/tools/named.py, drawtool.py): browser tabs on a 3440x1440 screen, where a
tab is about 10 px high in the picture a live model gets and its places are off by a tab."""

from __future__ import annotations

import base64
import io
import random
import time
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from alice.hud import client, ondemand
from alice.hud import companion as comp
from alice.hud.follow import FIT, Eyes, Follower, Mark, overlap
from alice.reflex import close_up
from alice.tools import drawtool, named
from alice.tools.base import ToolError
from alice.voice import live, one_model

W, H = 3440, 1440
AREA = {"left": 0, "top": 0, "width": W, "height": H}
TITLES = ["Dağ yürüyüşü - YouTube", "Ekmek tarifi - YouTube", "Gelen Kutusu", "Hava durumu", "Depo · GitHub", "Takvim", "Haberler",
          "Çeviri", "Harita", "Sözlük", "Belgeler", "Fotoğraflar", "Müzik", "Notlar", "Oyun", "Ayarlar", "Forum", "Mağaza"]
TABS = {t: (40.0 + 180 * i, 0.0, 216.0 + 180 * i, 26.0) for i, t in enumerate(TITLES)}
PAGE = {"YouTube": (1500.0, 900.0, 1600.0, 924.0)}  # a link in the page


class Desk:
    """A browser with its tabs, as UI Automation tells of it."""

    def __init__(self, monkeypatch):
        self.sent, self.things, self.tells = [], {**TABS, **PAGE}, True
        eyes = Eyes(control=self.control, named=self.named, box=lambda c: self.things.get(c))
        self.follower = Follower(self.sent.append, eyes, thread=False)
        her = comp.Companion(self.sent.append, ensure=lambda cfg: "", thread=False, follower=self.follower)
        her._hooked = True
        monkeypatch.setattr(comp, "ALICE", her)
        monkeypatch.setattr(ondemand, "ensure", lambda cfg=None: "")
        monkeypatch.setattr(client, "send", lambda m: self.sent.append(m) or True)
        monkeypatch.setattr(client, "drawing", True)
        self.screen = Image.new("RGB", (W, H), (30, 30, 34))
        d = ImageDraw.Draw(self.screen)
        for t, r in self.things.items():
            d.rectangle(r, fill=(60, 60, 70), outline=(110, 110, 120))
            d.text((r[0] + 26, r[1] + 7), t[:22], fill=(230, 230, 230))
        monkeypatch.setattr(close_up, "capture", lambda p: self.screen.crop((p.left, p.top, p.left + p.width, p.top + p.height)))
        real = drawtool.Picture
        monkeypatch.setattr(real, "_grab", lambda self, area: None)
        monkeypatch.setattr(drawtool, "Picture", lambda area=None: real(AREA))
        self.ctx = SimpleNamespace(config=SimpleNamespace(data={"hud": {}}), state={"close_looks": []})

    def control(self, r):
        if not self.tells:
            return None
        x, y = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        return next(((n, n, b) for n, b in self.things.items() if b[0] <= x < b[2] and b[1] <= y < b[3] and overlap(r, b) >= FIT), None)

    def named(self, r, name, screen):
        assert screen == (0, 0, W, H)
        return named.pick([named.Thing(n, b, n) for n, b in self.things.items()], name, r, (W, H)) if self.tells else None

    def draw(self, *marks, **kw):
        self.sent.clear()
        return drawtool.Draw().run(self.ctx, marks=list(marks), **kw)

    @property
    def at(self):
        """The middle of the last mark."""
        m = [m for m in self.sent if m["kind"] in ("circle", "box", "highlight")][-1]
        return m["x"] + m["w"] / 2, m["y"] + m["h"] / 2


@pytest.fixture
def desk(monkeypatch):
    return Desk(monkeypatch)


def said(rect, off=(0.0, 0.0), area=(0, 0, W, H)):
    """The box a model gives: thousandths, off by so many of them (down, across)."""
    l, t, r, b = rect
    x, y, w, h = area
    v = [(t - y) / h * 1000 + off[0], (l - x) / w * 1000 + off[1], (b - y) / h * 1000 + off[0], (r - x) / w * 1000 + off[1]]
    return [min(1000.0, max(0.0, n)) for n in v]


def on(rect, p):
    return rect[0] <= p[0] <= rect[2] and rect[1] - 1 <= p[1] <= rect[3] + 1


def test_the_tab_with_the_name_gets_the_mark_and_not_the_one_next_door(desk):
    want = TITLES[1]
    box = said(TABS[want], (2, 52))  # a tab too far to the right
    desk.draw({"shape": "circle", "box": box})
    assert on(TABS[TITLES[2]], desk.at), "by the place alone it lands next door, and looks certain"
    res = desk.draw({"shape": "circle", "box": box, "name": "YouTube"})
    assert on(TABS[want], desk.at) and f'circle on "{want}", which is not at the place you gave' in res.text
    assert not desk.ctx.state["close_looks"] or drawtool.SHOWN not in res.text, "Windows vouches for it: nothing to check"


def test_however_the_model_misses_the_named_tab_is_the_one_shown(desk):
    rnd, right, before = random.Random(7), 0, 0
    for n in range(200):
        t = TITLES[n % len(TITLES)]
        box = said(TABS[t], (rnd.gauss(0, 8), rnd.gauss(0, 25)))
        desk.draw({"shape": "circle", "box": box})
        before += on(TABS[t], desk.at)
        desk.draw({"shape": "circle", "box": box, "name": t})
        right += on(TABS[t], desk.at)
    assert right == 200 and before < 170, (right, before)


def test_a_title_that_is_cut_off_in_the_tab_is_enough(desk):
    desk.draw({"shape": "box", "box": said(TABS[TITLES[0]], (0, 60)), "name": "Dağ yürüyüşü - You"})
    assert on(TABS[TITLES[0]], desk.at)


def test_a_place_in_a_close_up_that_was_given_as_one_of_the_whole_screen(desk):
    """The box of a tab in a close-up of the tab strip: half a screen away from it."""
    res = desk.draw({"shape": "circle", "box": [100, 300, 800, 500], "name": "Takvim"})
    assert on(TABS["Takvim"], desk.at) and not res.is_error
    res = desk.draw({"shape": "circle", "box": [420, 100, 460, 160], "name": "YouTube"}, clear=True)  # there are three
    assert res.is_error and all(m["kind"] == "clear" for m in desk.sent) and not desk.follower.any
    assert '"YouTube" is not at the place you gave' in res.text and f'"{TITLES[0]}" at [0, 12, 18, 63]' in res.text


def test_places_in_the_last_close_up_can_be_given_as_such(desk):
    part = close_up.Region(0, 0, 860, 115)
    desk.ctx.state["close_up"] = (part, time.monotonic())
    desk.tells = False
    desk.draw({"shape": "circle", "box": said(TABS[TITLES[2]], area=(0, 0, 860, 115))}, picture="close_up")
    assert on(TABS[TITLES[2]], desk.at)
    desk.ctx.state["close_up"] = (part, time.monotonic() - 1000)
    with pytest.raises(ToolError, match="no close-up"):
        desk.draw({"shape": "circle", "box": [1, 1, 9, 9]}, picture="close_up")


def test_where_nothing_can_vouch_for_it_the_model_sees_its_own_mark(desk):
    desk.tells = False
    res = desk.draw({"shape": "circle", "box": said(TABS[TITLES[3]]), "name": TITLES[2]})
    assert drawtool.SHOWN in res.text and one_model.left_a_picture("draw", res.text)
    img = Image.open(io.BytesIO(base64.b64decode(desk.ctx.state["close_looks"][0])))
    pink = [i for i, (r, g, b) in enumerate(img.convert("RGB").getdata()) if r > 200 and g < 90 and 110 < b < 230]
    assert len(pink) > 300 and img.width >= 1200, "sharp, and the mark is in it"
    # It sees that it is next door, and points into this picture
    part, _at = desk.ctx.state["close_up"]
    desk.draw({"shape": "circle", "box": said(TABS[TITLES[2]], area=(part.left, part.top, part.width, part.height))},
              picture="close_up", clear=True)
    assert on(TABS[TITLES[2]], desk.at)


def test_a_chat_that_gets_no_pictures_is_told_in_words(desk):
    desk.tells = False
    del desk.ctx.state["close_looks"]
    assert drawtool.SHOWN not in desk.draw({"shape": "circle", "box": [500, 500, 600, 600]}).text


def test_a_thing_whose_name_is_in_another_language_is_still_shown_and_told(desk):
    res = desk.draw({"shape": "circle", "box": said(TABS["Ayarlar"]), "name": "Settings"})
    assert on(TABS["Ayarlar"], desk.at) and 'on "Ayarlar", and nothing there is called "Settings"' in res.text


def test_a_line_and_an_arrow_go_to_the_named_thing_too(desk):
    l, t, r, b = TABS["Takvim"]
    box = said(TABS["Takvim"], (0, 45))
    desk.draw({"shape": "line", "box": box, "name": "Takvim"})
    m = desk.sent[-1]
    assert (m["x1"], m["x2"], m["y1"], m["y2"]) == (l, r, b, b)
    end = [10, (l + r) / 2 / W * 1000 + 45]
    desk.draw({"shape": "arrow", "points": [[300, 500], end], "name": "Takvim"})
    assert on((l - 8, t, r + 8, b + 8), (desk.sent[-1]["x2"], desk.sent[-1]["y2"]))


def test_a_control_found_after_the_mark_was_drawn_gets_it_at_the_next_look(desk):
    m = Mark("a", (100.0, 0.0, 200.0, 26.0), time.monotonic() + 9, want="Takvim", screen=(0, 0, W, H))
    desk.follower.place([m])
    m.drawn = (100.0, 0.0, 200.0, 26.0)  # the drawing side had stopped waiting
    desk.sent.clear()
    desk.follower.look()
    l, _t, r, _b = TABS["Takvim"]
    assert desk.sent == [{"kind": "move", "id": "a", "dx": (l + r) / 2 - 150, "dy": 0.0}]
    desk.sent.clear()
    desk.follower.look()
    assert not desk.sent


# ------------------------------------------------------------------ which of them
def test_the_page_and_its_window_have_the_name_of_the_tab_and_are_not_it():
    tab = named.Thing("Dağ - YouTube", (0, 0, 180, 26), kind=50019)
    rows = [named.Thing("Dağ - YouTube", (0, 60, W, H), kind=50030), named.Thing("Dağ - YouTube", (0, 0, W, H), kind=50032), tab,
            named.Thing("Dağ - YouTube", (26, 5, 120, 20), kind=50020)]
    assert named.pick(rows, "YouTube", (4, 0, 176, 28), (W, H)).near is tab


def test_a_box_that_ends_above_the_screen_still_finds_its_tab(desk):
    desk.draw({"shape": "circle", "box": said(TABS["Takvim"], (-30, 0)), "name": "Takvim"})
    assert on(TABS["Takvim"], desk.at)


def test_a_link_and_the_words_in_it_are_one_place():
    rows = [named.Thing("Kaydet", (1000, 900, 1100, 940)), named.Thing("Kaydet", (1020, 908, 1080, 930))]
    got = named.pick(rows, "Kaydet", (10, 10, 60, 40), (W, H))
    assert got.near is None and len(got.far) == 1


@pytest.mark.parametrize("want,name,yes", [
    ("YouTube", "Dağ - YouTube", True), ("youtube", "YOUTUBE", True), ("Dağ yürü", "Dağ yürüyüşü - YouTube", True),
    ("Google Takvim", "Google Drive", False), ("Kaydet", "Farklı kaydet", True), ("", "x", False), ("Sil", "", False),
    ("Uzun bir video başlığı burada", "Uzun bir vide0 başlığı burada - YouTube", True)])
def test_what_counts_as_the_name(want, name, yes):
    assert bool(named.called(want, name)) is yes


# ------------------------------------------------------------------ the picture it all starts from
@pytest.mark.parametrize("size,out", [((1920, 1080), (1280, 720)), ((3440, 1440), (1484, 621)), ((5120, 1440), (1810, 509)),
                                      ((1080, 1920), (1080, 1920)), ((1280, 1024), (1280, 1024))])
def test_a_wide_screen_gets_as_many_pixels_as_another(monkeypatch, size, out):
    from alice.tools import computer, imaging

    w, h = size
    mon = {"left": 0, "top": 0, "width": w, "height": h}
    shot = SimpleNamespace(size=size, bgra=bytes(4 * w * h))

    class Cap:
        monitors = [mon, mon]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def grab(self, m):
            return shot

    monkeypatch.setattr(imaging, "screen_capture", Cap)
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)
    got = live.screen_frame()
    answer = Image.open(io.BytesIO(base64.b64decode(got)))
    assert answer.size == out
