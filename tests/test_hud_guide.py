"""Cross-platform HUD Guide primitives (issue #1367): point, circle, arrow, live rect snap, clipping, no cursor moves."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.hud import client, guide_overlay, style
from alice.hud.guide_overlay import GuideError, GuideOverlay, Target, clip_rect, snap
from alice.hud.model import HudModel
from alice.tools.base import ToolContext

BOUNDS = (0.0, 0.0, 1920.0, 1080.0)


class Sent:
    def __init__(self):
        self.msgs: list[dict] = []

    def __call__(self, kind, ttl=3.0, **fields):
        self.msgs.append({"kind": kind, "ttl": ttl, **fields})
        return True


class Wrapper:
    """A UI Automation element whose rect can move (the window was dragged, DPI changed) after it was listed."""

    def __init__(self, rect):
        self.r = rect

    def rectangle(self):
        left, top, right, bottom = self.r
        return SimpleNamespace(left=left, top=top, right=right, bottom=bottom)


def overlay(ctx=None, **kw):
    sent = Sent()
    return GuideOverlay(ctx, send=sent, bounds=lambda: BOUNDS, **kw), sent


# ------------------------------------------------------------------------------------------- HUD model / style
def test_model_accepts_guide_shapes_and_rejects_degenerate_ones():
    m = HudModel(max_items=10)
    assert m.apply({"kind": "circle", "x": 10, "y": 10, "w": 40, "h": 20, "id": "guide:circle"}, 0.0)
    assert m.apply({"kind": "guide_arrow", "x1": 0, "y1": 0, "x2": 100, "y2": 50, "id": "guide:arrow"}, 0.0)
    assert not m.apply({"kind": "circle", "x": 10, "y": 10, "w": 0, "h": 20}, 0.0)
    assert not m.apply({"kind": "box", "x": 10, "y": 10, "w": 1, "h": 20}, 0.0)
    assert not m.apply({"kind": "guide_arrow", "x1": 5, "y1": 5, "x2": 6, "y2": 6}, 0.0)  # zero-length
    assert m.apply({"kind": "label", "text": "other", "id": "voice"}, 0.0)
    assert m.apply({"kind": "clear", "prefix": "guide:"}, 0.0)
    assert [i.id for i in m.items] == ["voice"]


def test_style_lays_out_and_renders_circle_and_arrow_and_drops_off_screen_shapes():
    m = HudModel(max_items=10)
    m.apply({"kind": "circle", "x": 100, "y": 100, "w": 80, "h": 30, "id": "guide:circle"}, 0.0)
    m.apply({"kind": "guide_arrow", "x1": 400, "y1": 400, "x2": 600, "y2": 300, "id": "guide:arrow"}, 0.0)
    m.apply({"kind": "circle", "x": 5000, "y": 5000, "w": 80, "h": 30, "id": "guide:far"}, 0.0)
    sprites = style.layout(m.visible(), 1920, 1080)
    assert [s.item.kind for s in sprites] == ["circle", "guide_arrow"]
    for sp in sprites:
        img = style.render(sp, 1080)
        assert img.size == (sp.w, sp.h) and img.getbbox() is not None  # something was drawn
    arrow = sprites[1]
    assert arrow.x <= 400 and arrow.x + arrow.w >= 600 and arrow.y <= 300 and arrow.y + arrow.h >= 400


def test_arrow_curve_starts_and_ends_on_the_points():
    pts = style.arrow_curve(0, 0, 100, 0)
    assert pts[0] == (0, 0) and pts[-1] == (100, 0) and min(p[1] for p in pts) < 0 or max(p[1] for p in pts) > 0


def test_guide_text_reaches_the_island():
    m = HudModel(max_items=10)
    m.apply({"kind": "circle", "x": 1, "y": 1, "w": 40, "h": 20, "text": "Click Save here"}, 0.0)
    assert [e.title for e in style.entries(m.visible())] == ["Click Save here"]


@pytest.mark.parametrize("shape", ["circle", "box", "arrow", "pointer"])
def test_a_steps_sentence_is_in_the_island_and_not_the_name_of_what_it_points_at(shape):
    """Guide draws the sentence and then the shape (#1580): the newer one used to take its place."""
    m, sent = HudModel(max_items=10), []
    g = GuideOverlay(send=lambda kind, **f: sent.append({"kind": kind, **f}) or True, bounds=lambda: BOUNDS)
    target = Target(rect=(900, 130, 1000, 170))

    def titles():
        for msg in sent:
            m.apply(msg, 0.0)
        return [e.title for e in style.entries(m.visible())]

    g.label("2/4  Click Save to keep your changes")
    if shape == "arrow":
        g.arrow(Target(point=(400, 400)), target, "Save")
    else:
        getattr(g, "point" if shape == "pointer" else shape)(target, "Save")
    assert titles() == ["2/4 Click Save to keep your changes", "Save"]
    # only Guide's own names step back: news still comes first
    m.apply({"kind": "label", "id": "mail", "text": "New mail", "ttl": 5}, 0.0)
    assert [e.title for e in style.entries(m.visible())][0] == "New mail"


def test_a_running_guide_shows_the_steps_sentence_on_the_hud(monkeypatch):
    from alice.modes import guide

    m = HudModel()
    monkeypatch.setattr(guide_overlay, "_ensure_hud", lambda cfg: "")
    monkeypatch.setattr(guide_overlay, "screen_bounds", lambda: BOUNDS)
    monkeypatch.setattr(client, "show", lambda kind, **f: m.apply({"kind": kind, **f}, 0.0))
    draw, _clear = guide.hud_drawer()
    draw(2, 4, guide.GuideStep("Click Save to keep your changes", target="Save"), (900, 130, 1000, 170))
    isl = style.Island(1920, 1080)
    isl.update(style.entries(m.visible()), 0.0)
    assert isl.current.title == "2/4 Click Save to keep your changes"
    assert {s.key for s in style.layout(m.visible(), 1920, 1080)} >= {"guide:circle"}


# ------------------------------------------------------------------------------------------- snapping and clipping
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_box_snaps_to_the_live_element_rect_at_any_dpi(scale):
    # The element list was read before the window moved; drawing re-reads the rect (physical pixels at this DPI).
    w = Wrapper((100 * scale, 100 * scale, 300 * scale, 140 * scale))
    ctx = SimpleNamespace(state={"ui_elems": {7: w}})
    g, sent = overlay(ctx)
    w.r = (400 * scale, 220 * scale, 600 * scale, 260 * scale)  # moved since ui_elements
    out = g.box(Target(element_id=7), "Search here")
    live = w.r
    assert abs(out["x"] - live[0]) <= 2 and abs(out["y"] - live[1]) <= 2
    assert abs(out["x"] + out["w"] - live[2]) <= 2 and abs(out["y"] + out["h"] - live[3]) <= 2
    assert sent.msgs[-1]["kind"] == "box" and sent.msgs[-1]["id"] == "guide:box"


def test_browser_element_target_is_read_through_the_page():
    g, sent = overlay(None, resolve=lambda ctx, t: snap(ctx, t, dom=lambda c, ref: (500.0, 300.0, 700.0, 340.0)))
    out = g.circle(Target(browser_element=3), "Type here")
    assert out["x"] == 492 and out["y"] == 292 and out["w"] == 216 and out["h"] == 56  # 8 px margin around it


def test_missing_or_gone_elements_are_reported():
    with pytest.raises(GuideError, match="ui_elements first"):
        snap(SimpleNamespace(state={}), Target(element_id=1))

    class Gone:
        def rectangle(self):
            raise RuntimeError("element not available")

    with pytest.raises(GuideError, match="no longer on screen"):
        snap(SimpleNamespace(state={"ui_elems": {1: Gone()}}), Target(element_id=1))
    with pytest.raises(GuideError):
        snap(None, Target())


def test_shapes_are_clipped_to_the_monitors_and_off_screen_ones_rejected():
    assert clip_rect((1900, 1000, 2100, 1200), BOUNDS) == (1900, 1000, 1920, 1080)
    assert clip_rect((3000, 3000, 3100, 3100), BOUNDS) is None
    g, sent = overlay()
    out = g.box(Target(rect=(1880, 1050, 2000, 1200)))
    assert out["x"] + out["w"] <= 1920 and out["y"] + out["h"] <= 1080
    with pytest.raises(GuideError, match="off screen"):
        g.circle(Target(rect=(5000, 5000, 5100, 5100)))
    with pytest.raises(GuideError, match="off screen"):
        g.point(Target(point=(-50, 20)))


def test_arrow_ends_at_the_target_edge_and_zero_length_is_rejected():
    g, sent = overlay()
    out = g.arrow(Target(point=(100, 500)), Target(rect=(900, 480, 1100, 520)), "step 2")
    assert out["x2"] == 900 and out["y2"] == 500  # the left edge, not the middle of the control
    with pytest.raises(GuideError, match="no length"):
        g.arrow(Target(point=(1000, 500)), Target(rect=(900, 480, 1100, 520)))


def test_point_glides_the_hud_pointer_and_never_moves_the_real_cursor(monkeypatch):
    from alice.tools import computer

    moved: list = []
    monkeypatch.setattr(computer, "_pyautogui", lambda: moved.append("pyautogui") or SimpleNamespace())
    g, sent = overlay()
    out = g.point(Target(rect=(100, 100, 200, 140)), "Search here")
    assert out["kind"] == "cursor" and out["action"] == "point" and (out["x"], out["y"]) == (150, 120)
    g.circle(Target(rect=(100, 100, 200, 140)))
    g.arrow(Target(point=(10, 10)), Target(rect=(100, 100, 200, 140)))
    assert moved == []  # cursor delta 0 px: nothing touched the OS pointer


def test_label_and_clear(monkeypatch):
    g, sent = overlay()
    g.label("Open the File menu")
    assert sent.msgs[-1]["kind"] == "label" and sent.msgs[-1]["id"] == "guide:label"
    with pytest.raises(GuideError):
        g.label("  ")
    raw: list = []
    monkeypatch.setattr(client, "send", lambda msg: raw.append(msg) or True)
    assert GuideOverlay(None, bounds=lambda: BOUNDS).clear()
    assert raw[-1] == {"kind": "clear", "prefix": "guide:"}


def test_kill_switch_clears_the_annotations(monkeypatch):
    from alice.safety.killswitch import global_kill_switch

    registered: list = []
    monkeypatch.setattr(guide_overlay, "_kill_hooked", False)
    monkeypatch.setattr(global_kill_switch, "register_callback", lambda cb: registered.append(cb))
    raw: list = []
    monkeypatch.setattr(client, "send", lambda msg: raw.append(msg) or True)
    overlay()
    assert len(registered) == 1
    registered[0]()
    assert {"kind": "clear", "prefix": "guide:"} in raw  # an earlier test's words may be taken away in the same moment (#1682)


# ------------------------------------------------------------------------------------------- the tool
def test_guide_tool_draws_on_the_hud(monkeypatch, tmp_path):
    from alice.tools.guidetool import Guide

    raw: list = []
    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: raw.append(msg) or True)
    monkeypatch.setattr(guide_overlay, "screen_bounds", lambda: BOUNDS)
    ctx = ToolContext(cwd=tmp_path, config=SimpleNamespace(data={}))
    ctx.state["ui_elems"] = {4: Wrapper((300, 200, 420, 240))}
    tool = Guide()
    assert tool.risk == "read"
    out = tool.run(ctx, action="point", element_id=4, text="Click Save here")
    assert not out.is_error and "point shown at 360, 220" in out.text and raw[-1]["kind"] == "cursor"
    out = tool.run(ctx, action="arrow", from_x=50, from_y=50, element_id=4)
    assert not out.is_error and raw[-1]["kind"] == "guide_arrow"
    out = tool.run(ctx, action="circle", x=5000, y=5000, w=10, h=10)
    assert out.is_error and "off screen" in out.text
    assert not tool.run(ctx, action="clear").is_error and raw[-1] == {"kind": "clear", "prefix": "guide:"}


def test_guide_tool_says_so_when_the_hud_is_off(monkeypatch, tmp_path):
    from alice.tools.guidetool import Guide

    monkeypatch.setattr(client, "active", False)
    out = Guide().run(ToolContext(cwd=tmp_path, config=SimpleNamespace(data={})), action="point", x=1, y=1)
    # No HUD listens and none can open here (conftest): the model is told to say the steps in words (#1557)
    assert out.is_error and "overlay (HUD)" in out.text and "in words" in out.text
