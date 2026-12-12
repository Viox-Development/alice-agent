"""HUD drawing paths the other HUD tests don't reach: the Windows variable font, text and wrap edge cases, glass over
a captured background, the progress ring in the Island, a background capture that fails, the square edge glow, the
pointer before it is shown, and the client's toggle. Nothing opens a window; PIL draws into memory."""

from __future__ import annotations

from PIL import Image, ImageDraw

from alice.hud import client, style
from alice.hud.style import Entry, Island


def test_the_variable_segoe_font_is_used_when_windows_has_it(monkeypatch):
    axes = []

    class VarFont:
        size = 15

        def set_variation_by_axes(self, a):
            axes.append(a)

    def truetype(path, size):
        if path.endswith("SegUIVar.ttf"):
            return VarFont()
        raise OSError(path)

    style.font.cache_clear()
    monkeypatch.setattr(style.ImageFont, "truetype", truetype)
    try:
        assert isinstance(style.font(15, 600, display=False), VarFont)
        assert isinstance(style.font(30, 300), VarFont)
    finally:
        style.font.cache_clear()
    assert axes == [[600, 10], [300, 36]]


def test_text_draws_nothing_for_an_empty_string_and_centres_on_m():
    img = Image.new("RGBA", (200, 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = style.font(16)
    style.text(d, (100, 20), "", f, (255, 255, 255, 255), "mm")
    assert img.getbbox() is None
    style.text(d, (100, 20), "HUD", f, (255, 255, 255, 255), "mm")
    left, _top, right, _bottom = img.getbbox()
    assert abs((left + right) / 2 - 100) <= 3  # centred on x


def test_a_long_last_line_is_cut_to_fit_with_an_ellipsis():
    f = style.font(14)
    lines = style._wrap("one " + "x" * 80 + " more", f, 60, max_lines=2)  # an unbreakable word on the last line
    assert len(lines) == 2 and lines[-1].endswith("…")
    assert style._tw(lines[-1], f) <= 60


def test_a_tiny_radius_is_a_plain_rectangle():
    assert style.squircle((0, 0, 10, 5), 0.2) == [(0, 0), (10, 0), (10, 5), (0, 5)]


def test_shadow_darkens_under_the_shape_only():
    img = Image.new("RGBA", (120, 80), (0, 0, 0, 0))
    style._shadow(img, (20, 10, 100, 50), 10, 1.0)
    assert img.getpixel((60, 40))[3] > 0 and img.getpixel((2, 78))[3] == 0


def test_entry_colour_follows_severity():
    assert Entry("a", "status", "dot", "T", severity="critical").rgb == style.RED
    assert Entry("a", "status", "dot", "T", severity="odd").rgb == style.BLUE


def test_a_status_with_progress_is_wider_and_draws_the_ring():
    k = 1.0
    plain = Entry("d", "status", "dot", "Download", value="40%")
    busy = Entry("d", "status", "dot", "Download", value="40%", progress=0.4)
    assert style.island_layout(busy, k).w == style.island_layout(plain, k).w + 26 * k
    lay = style.island_layout(busy, k)
    a = style._content(style._sig(plain), round(lay.w), round(lay.h), k)
    b = style._content(style._sig(busy), round(lay.w), round(lay.h), k)
    assert a.tobytes() != b.tobytes()


def test_glass_shows_the_captured_background_through_it():
    k = 1.0
    e = Entry("s", "status", "dot", "Ready")
    lay = style.island_layout(e, k)
    box = (100, 20, 100 + lay.w, 20 + lay.h)
    red = Image.new("RGBA", (500, 200), (255, 0, 0, 255))
    with_bg, plain = Image.new("RGBA", (500, 200)), Image.new("RGBA", (500, 200))
    style.draw_island(with_bg, e, box, lay.r, k, 1.0, backdrop=red)
    style.draw_island(plain, e, box, lay.r, k, 1.0)
    inside = (110, round(20 + lay.h / 2))
    r, g, b, _a = with_bg.getpixel(inside)
    assert r > g and r > b  # red shows through the white veil
    assert plain.getpixel(inside) != with_bg.getpixel(inside)


def test_island_uses_clear_glass_when_the_background_capture_fails():
    def broken():
        raise RuntimeError("screen locked")

    isl = Island(1920, 1080, backdrop=broken)
    isl.update([Entry("s", "status", "dot", "Ready")], 0.0)
    for t in range(30):
        img, _moving = isl.frame(t / 60)
    assert img.getbbox() is not None


def test_square_edge_glow_fades_from_its_corner():
    style._edge_mask.cache_clear()
    m = style._edge_mask(40, 40, True, True)
    assert m.getpixel((0, 0)) > m.getpixel((m.width - 1, m.height - 1))


def test_pointer_before_it_is_shown_draws_nothing():
    assert style.Pointer(1080).frame(1.0) == (None, 0.0, 0.0, False)


def test_blur_keeps_the_size_and_softens_edges():
    img = Image.new("RGB", (80, 40), (0, 0, 0))
    ImageDraw.Draw(img).rectangle((40, 0, 80, 40), fill=(255, 255, 255))
    out = style.blur_backdrop(img, 1.0)
    assert out.size == (80, 40) and 0 < out.getpixel((40, 20))[0] < 255


def test_preview_over_a_background_uses_frosted_glass():
    bg = Image.new("RGB", (640, 360), (200, 30, 30))
    items = [{"kind": "card", "title": "Fuel low", "text": "Land soon", "severity": "warn"}]
    framed, bare = style.preview(items, 640, 360, background=bg), style.preview(items, 640, 360)
    assert framed.size == bare.size == (640, 360)
    assert framed.tobytes() != bare.tobytes()


def test_toggle_sends_one_datagram(monkeypatch):
    sent = []
    monkeypatch.setattr(client, "send", lambda msg: sent.append(msg) or True)
    assert client.toggle() is True and sent == [{"kind": "toggle"}]
