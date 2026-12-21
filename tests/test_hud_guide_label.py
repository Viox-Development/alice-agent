"""Guide's label on the HUD (#1572): its text size, its background and the label beside the shape. PIL draws into
memory; nothing opens a window."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.hud import ondemand, style
from alice.hud.guide_overlay import GuideOverlay, Target
from alice.hud.model import HudModel, Item

SW, SH = 1920, 1080


def cfg(**hud):
    return SimpleNamespace(data={"hud": hud})


def item(kind: str = "label", **data) -> Item:
    return Item(kind, {"severity": "info", "label_size": "normal", "label_bg": "glass", **data}, 0.0, 9.0, "guide:x", 1)


def drawn(hud: dict) -> tuple[GuideOverlay, list[dict]]:
    sent: list[dict] = []
    ctx = SimpleNamespace(config=cfg(**hud), state={})
    return GuideOverlay(ctx, send=lambda kind, **f: sent.append({"kind": kind, **f}) or True,
                        bounds=lambda: (0, 0, SW, SH)), sent


# ------------------------------------------------------------------ settings -> message
def test_defaults_and_unknown_values():
    default = {"label_size": "normal", "label_bg": "glass", "label_near": False}
    assert ondemand.guide_label(None) == default
    assert ondemand.guide_label(cfg(guide_label_size="huge", guide_label_background=7, guide_label_near="yes")) == default


def test_the_two_processes_know_the_same_choices():
    from alice.app.server import AppState

    assert set(ondemand.LABEL_SIZES) == set(style.LABEL_SIZES)
    assert set(ondemand.LABEL_BACKGROUNDS) == set(style.LABEL_BACKGROUNDS)
    assert set(AppState.ASSISTANT_SETTINGS["hud", "guide_label_size"]) == set(style.LABEL_SIZES)
    assert set(AppState.ASSISTANT_SETTINGS["hud", "guide_label_background"]) == set(style.LABEL_BACKGROUNDS)


def test_every_guide_drawing_carries_the_chosen_style():
    g, sent = drawn({"guide_label_size": "large", "guide_label_background": "dark", "guide_label_near": True})
    g.label("Click Save")
    g.circle(Target(rect=(100, 100, 200, 140)), "Save")
    g.arrow(Target(point=(600, 600)), Target(rect=(100, 100, 200, 140)), "here")
    g.point(Target(point=(50, 50)), "here")
    assert [m["kind"] for m in sent] == ["label", "circle", "guide_arrow", "cursor"]
    assert all((m["label_size"], m["label_bg"], m["label_near"]) == ("large", "dark", True) for m in sent)


# ------------------------------------------------------------------ the label in the Island
def test_large_text_makes_the_label_larger_and_a_long_one_wraps_whole():
    words = "Open the File menu at the top left, then choose Save as and pick a folder you will remember"
    layouts = {}
    for size in style.LABEL_SIZES:
        e = style.entries([item(text=words, label_size=size)])[0]
        assert (e.title, e.value, e.size) == (words, "", size)
        layouts[size] = style.island_layout(e, 1.0)
        lines = style._title_lines(words, 1.0, style.LABEL_SIZES[size])
        assert " ".join(lines) == words, "nothing of the step is cut"
        assert layouts[size].w <= style.Island.MAX_W + 1 and layouts[size].h <= style.Island.MAX_H
    assert layouts["large"].h > layouts["normal"].h


def test_the_longest_guide_label_is_drawn_whole(monkeypatch):
    """A 120-character label ran wider than the Island's canvas, so its beginning and end were cut off."""
    monkeypatch.setattr(style, "_tw", lambda s, f, tracking=0.0: int(len(s) * f.size * 0.6))  # as wide as Segoe UI
    for size in style.LABEL_SIZES:
        img = style.preview([{"kind": "label", "id": "guide:label", "text": "Choose the folder " * 6 + "and Save it",
                              "label_size": size, "label_bg": "glass"}], SW, SH)
        left, _top, right, _bottom = img.getbbox()
        canvas = style.Island(SW, SH)
        assert left > canvas.x and right < canvas.x + canvas.cw, "whole, with room for its shadow"


def test_a_label_keeps_the_words_as_written():
    e = style.entries([item(text="Click  tab 2")])[0]
    assert (e.title, e.value) == ("Click tab 2", "")
    other = style.entries([Item("label", {"text": "Fuel ~6 min", "severity": "info"}, 0.0, 9.0, "fuel", 1)])[0]
    assert (other.title, other.value, other.wrap) == ("Fuel", "~6 min", False)  # the rest of the HUD is unchanged


@pytest.mark.parametrize("behind", [(255, 255, 255), (0, 0, 0)])
@pytest.mark.parametrize("bg", ["light", "dark"])
def test_a_solid_background_reads_the_same_over_any_window(bg, behind):
    """The text and what is behind it keep a WCAG AA contrast whatever the screen shows."""
    from PIL import Image

    e = style.entries([item(text="Click Save", label_bg=bg)])[0]
    lay = style.island_layout(e, 1.0)
    img = Image.new("RGBA", (500, 200), (*behind, 255))
    style.draw_island(img, e, (100, 60, 100 + lay.w, 60 + lay.h), lay.r, 1.0, 1.0,
                      backdrop=Image.new("RGB", (500, 200), behind))
    ground = img.getpixel((round(100 + lay.w - 8), round(60 + lay.h / 2)))[:3]
    ink = style.INK.get(bg, style.LABEL)

    def lum(c):
        v = [x / 255 / 12.92 if x / 255 <= 0.04045 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

    hi, lo = sorted((lum(ground), lum(ink)), reverse=True)
    assert (hi + 0.05) / (lo + 0.05) >= 7


def test_changing_the_style_redraws_the_same_label():
    isl = style.Island(SW, SH)
    isl.update(style.entries([item(text="Click Save")]), 0.0)
    before = (isl.w.target, style._sig(isl.current))
    isl.update(style.entries([item(text="Click Save", label_size="large", label_bg="dark")]), 1.0)
    assert isl.w.target > before[0] and style._sig(isl.current) != before[1]


# ------------------------------------------------------------------ the label beside the shape
def tag(kind: str, **data) -> style.Sprite | None:
    data.setdefault("text", "Save")
    data.setdefault("label_near", True)
    sprites = [s for s in style.layout([item(kind, **data)], SW, SH) if s.key.endswith(":tag")]
    return sprites[0] if sprites else None


def inner(sp: style.Sprite) -> tuple[int, int, int, int]:
    m = style.MARGIN
    return sp.x + m, sp.y + m, sp.x + sp.w - m, sp.y + sp.h - m


def test_off_by_default_and_never_without_words():
    assert tag("box", x=100, y=100, w=80, h=30, label_near=False) is None
    assert tag("box", x=100, y=100, w=80, h=30, text="  ") is None
    assert tag("label", text="Click Save") is None  # nothing to sit beside


def test_under_the_shape_else_wherever_it_fits_whole():
    l, t, r, b = inner(tag("circle", x=800, y=400, w=80, h=30))
    assert t > 430 and l < 840 < r
    assert inner(tag("box", x=800, y=1040, w=80, h=30))[3] < 1040  # at the bottom: above it
    l, t, r, b = inner(tag("box", x=0, y=300, w=20, h=20))  # at the left edge: moved in, still under it
    assert l >= 0 and t > 320
    l, _t, _r, _b = inner(tag("box", x=100, y=2, w=300, h=1076))  # as tall as the screen: to its right
    assert l > 400
    l, t, r, b = inner(tag("box", x=0, y=0, w=SW, h=SH))  # the whole screen: inside it
    assert l >= 0 and t >= 0 and r <= SW and b <= SH


@pytest.mark.parametrize("head,side", [((900, 520), "left"), ((100, 520), "right"), ((520, 900), "above"),
                                       ((520, 100), "below")])
def test_an_arrows_label_sits_behind_its_tail(head, side):
    l, t, r, b = inner(tag("guide_arrow", x1=500, y1=500, x2=head[0], y2=head[1]))
    assert {"left": r < 500, "right": l > 500, "above": b < 500, "below": t > 500}[side]


def test_the_pointers_label_is_clear_of_the_pointer_and_off_screen_shapes_have_none():
    assert inner(tag("cursor", x=600, y=600))[1] > 624
    assert tag("cursor", x=-50, y=600) is None and tag("box", x=3000, y=10, w=50, h=50) is None


def test_the_label_beside_a_shape_is_drawn_in_its_background_and_goes_with_it():
    seen = {}
    for bg in style.LABEL_BACKGROUNDS:
        sp = tag("box", x=800, y=400, w=80, h=30, label_bg=bg, label_size="large")
        img = style.render(sp, SH)
        seen[bg] = img.getpixel((style.MARGIN + 6, img.height // 2))
    assert min(seen["light"][:3]) > 240 and max(seen["dark"][:3]) < 40 and seen["glass"][3] > 200
    m = HudModel()
    m.apply({"kind": "circle", "id": "guide:circle", "x": 10, "y": 10, "w": 50, "h": 50, "text": "Save",
             "label_size": "normal", "label_bg": "glass", "label_near": True, "ttl": 8}, 0.0)
    assert {s.key for s in style.layout(m.visible(), SW, SH)} == {"guide:circle", "guide:circle:tag"}
    m.apply({"kind": "clear", "prefix": "guide:"}, 1.0)
    assert style.layout(m.visible(), SW, SH) == []
