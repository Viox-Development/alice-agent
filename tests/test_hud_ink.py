"""ALICE's words beside her pointer and what she draws (alice/hud/ink.py). PIL draws into memory; no window opens."""

from __future__ import annotations

import math
import queue
from types import SimpleNamespace

import pytest

from alice.hud import ink, style, window
from alice.hud.model import MAX_DRAWN, HudModel, parse, read_seconds

SW, SH = 1920, 1080
ONE = [(0, 0, SW, SH)]
MARKS = [
    {"kind": "line", "x1": 100, "y1": 100, "x2": 400, "y2": 120},
    {"kind": "highlight", "x": 100, "y": 100, "w": 300, "h": 24},
    {"kind": "pen", "points": [[100, 100], [150, 140], [220, 90]]},
    {"kind": "note", "x": 300, "y": 300, "text": "Kaydet\n[x] Dosya\n[ ] Kaydet\n- son"},
    {"kind": "badge", "x": 300, "y": 300, "text": "2"},
    {"kind": "circle", "x": 100, "y": 100, "w": 120, "h": 40},
    {"kind": "guide_arrow", "x1": 100, "y1": 100, "x2": 300, "y2": 260},
]


def one(msg: dict, now: float = 0.0):
    m = HudModel()
    assert m.apply({"ttl": 9, "id": "guide:t", **msg}, now), msg
    return m.items[-1]


# ------------------------------------------------------------------ what comes in
@pytest.mark.parametrize("msg", MARKS)
def test_every_mark_is_taken_drawn_and_moved(msg):
    m = HudModel()
    assert m.apply({**msg, "id": "guide:a", "ttl": 9, "tint": "aqua"}, 0.0)
    before = style.layout(m.visible(), SW, SH)[0]
    img = style.render(before, SH)
    assert img.size == (before.w, before.h) and img.getchannel("A").getextrema()[1] > 60, "something is to be seen"
    assert m.apply({"kind": "move", "id": "guide:a", "dx": 30, "dy": -20}, 1.0)
    after = style.layout(m.visible(), SW, SH)[0]
    assert (after.x - before.x, after.y - before.y, after.w, after.h) == (30, -20, before.w, before.h)
    assert (after.item.seq, after.item.until) == (before.item.seq, before.item.until), "the same drawing, for as long as before"


@pytest.mark.parametrize("bad", [
    {"kind": "pen", "points": [[1, 1]]}, {"kind": "pen", "points": [[1, 1], [1, 1]]}, {"kind": "pen", "points": [[1, "a"], [2, 2]]},
    {"kind": "line", "x1": 5, "y1": 5, "x2": 6, "y2": 6}, {"kind": "note", "x": 1, "y": 1, "text": " "},
    {"kind": "note", "x": 1, "y": 1, "text": "a", "beside": [1, 2]}, {"kind": "badge", "x": 1, "text": "1"},
    {"kind": "say", "text": ""}, {"kind": "highlight", "x": 1, "y": 1, "w": 0, "h": 5},
])
def test_what_can_not_be_drawn_is_not_taken(bad):
    assert HudModel().apply(bad, 0.0) is False


def test_moving_something_that_is_gone_changes_nothing():
    m = HudModel()
    assert parse(b'{"kind": "move", "id": "x", "dx": 1, "dy": 1}') is not None
    assert m.apply({"kind": "move", "id": "x", "dx": 1, "dy": 1}, 0.0) is False


def test_drawings_and_notifications_do_not_push_each_other_out():
    m = HudModel()
    for i in range(6):
        m.apply({"kind": "card", "title": f"n{i}", "ttl": 9}, 0.0)
    for i in range(MAX_DRAWN + 5):
        m.apply({"kind": "badge", "x": i, "y": 5, "text": "1", "id": f"guide:{i}", "ttl": 9}, 0.0)
    kinds = [i.kind for i in m.items]
    assert kinds.count("card") == 6 and kinds.count("badge") == MAX_DRAWN


# ------------------------------------------------------------------ strokes
def test_part_of_a_line_is_as_long_as_it_says():
    pts = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0)]
    half = ink.part(pts, 0.5)
    assert half[-1] == (100.0, 0.0)
    assert ink.part(pts, 1.0) == pts and ink.part(pts, 0.0)[-1] == (0.0, 0.0)


def test_a_freehand_line_goes_through_its_points():
    pts = [(0.0, 0.0), (50.0, 40.0), (100.0, 0.0), (150.0, 40.0)]
    line = ink.smooth(pts)
    assert all(min(math.dist(p, q) for q in line) < 0.01 for p in pts) and len(line) > len(pts)


@pytest.mark.parametrize("back", [(255, 255, 255), (20, 20, 24)])
def test_a_stroke_is_seen_on_light_and_on_dark(back):
    from PIL import Image

    sp = style.layout([one({"kind": "line", "x1": 100, "y1": 100, "x2": 300, "y2": 100, "tint": "aqua"})], SW, SH)[0]
    img = Image.new("RGBA", (sp.w, sp.h), (*back, 255))
    img.alpha_composite(style.render(sp, SH))
    r, g, b = img.getpixel((sp.w // 2, sp.h // 2))[:3]
    assert max(abs(r - back[0]), abs(g - back[1]), abs(b - back[2])) > 60


@pytest.mark.parametrize("w,h", [(130, 36), (36, 36), (20, 200), (600, 24)])
def test_a_ring_goes_round_the_thing_and_not_across_its_neighbours(w, h):
    g = ink.GAP
    pts = ink.loop(-g, -g, w + 2 * g, h + 2 * g, g)
    assert math.dist(pts[0], pts[-1]) < 0.01
    assert all(-g - 0.01 <= x <= w + g + 0.01 and -g - 0.01 <= y <= h + g + 0.01 for x, y in pts), "nothing beside it is touched"
    assert not any(0 < x < w and 0 < y < h for x, y in pts), "and the thing itself is whole"


def test_a_ring_with_room_is_round():
    pts = ink.loop(0, 0, 100, 100, 20)
    assert all(abs(math.dist(p, (50, 50)) - 50) < 0.5 for p in pts)


def test_a_large_ring_fades_in_and_a_small_one_is_drawn_on():
    small = style.layout([one({"kind": "circle", "x": 100, "y": 100, "w": 120, "h": 40})], SW, SH)[0]
    large = style.layout([one({"kind": "circle", "x": 50, "y": 50, "w": 1700, "h": 900})], SW, SH)[0]
    assert ink.draws_on(small) and not ink.draws_on(large)


def test_a_note_stays_on_the_screen_and_beside_its_thing():
    corner = style.layout([one({"kind": "note", "x": SW - 5, "y": SH - 5, "text": "köşede\n- iki"})], SW, SH)[0]
    m = round(style.MARGIN)
    assert corner.x + corner.w - m <= SW and corner.y + corner.h - m <= SH
    thing = [1700, 400, 1850, 440]  # no room on its right
    sp = style.layout([one({"kind": "note", "x": 0, "y": 0, "text": "burada", "beside": thing})], SW, SH)[0]
    assert sp.x + sp.w - m <= thing[0], "on the left of it"


# ------------------------------------------------------------------ her words
def bubble(text: str = "Merhaba!", tip=(400.0, 400.0), now: float = 0.0, **more):
    b = ink.Bubble(1.0)
    b.update(one({"kind": "say", "text": text, "turn": 1, "id": "say", "ttl": 20, **more}, now), now)
    return b


def settled(b, tip, start=0.0, screens=ONE):
    for i in range(90):  # the words are written by then
        out = b.frame(start + i / 60, tip, screens)
    return out


@pytest.mark.parametrize("tip", [(10, 10), (SW - 4, 10), (10, SH - 4), (SW - 4, SH - 4), (900, 500)])
def test_the_words_are_never_cut_off_by_the_screens_edge(tip):
    img, x, y, moving = settled(bubble("Bu cümle iki satıra yayılacak kadar uzun olsun diye biraz daha yazıyorum."), tip)
    m = round(style.MARGIN)
    left, top, right, bottom = x + m, y + m, x + img.width - m, y + img.height - m
    assert left >= 0 and top >= 0 and right <= SW and bottom <= SH and not moving
    assert not (left < tip[0] < right and top < tip[1] < bottom), "not over the pointer itself"


def test_on_the_second_monitor_the_words_stay_on_it():
    screens = [(0, 0, SW, SH), (SW, 0, 1280, 720)]
    img, x, y, _ = settled(bubble(), (SW + 1270, 700), screens=screens)
    m = round(style.MARGIN)
    assert x + m >= SW and x + img.width - m <= SW + 1280 and y + img.height - m <= 720


def test_a_long_answer_turns_its_pages_and_never_grows(monkeypatch):
    monkeypatch.setattr(style, "_tw", lambda s, f, tracking=0.0: int(len(s) * f.size * 0.55))
    text = " ".join(f"kelime{i}" for i in range(120))
    all_of = ink.pages(text, 1.0)
    assert len(all_of) > 2 and " ".join(" ".join(p) for p in all_of) == text, "no word is lost"
    b, now, seen, tallest = bubble(text), 0.0, [], 0
    while len(seen) < len(all_of) and now < 200:
        img, *_ = b.frame(now, (400, 400), ONE)
        tallest = max(tallest, img.height)
        if not seen or seen[-1] != b.lines(now):
            seen.append(b.lines(now))
        now += 0.1
    assert seen == all_of and tallest <= (21 * ink.BUBBLE_LINES + 21) + 2 * style.MARGIN + 4
    assert now >= sum(read_seconds(" ".join(p)) for p in all_of[:-1]) - 1


def test_words_that_keep_coming_leave_the_page_where_it_is(monkeypatch):
    monkeypatch.setattr(style, "_tw", lambda s, f, tracking=0.0: int(len(s) * f.size * 0.55))
    b = bubble("bir iki")
    first = b.lines(0.1)
    m = HudModel()
    m.apply({"kind": "say", "text": "bir iki üç dört " + "beş " * 80, "turn": 1, "id": "say", "ttl": 20}, 0.2)
    m.items[0].seq = 99
    b.update(m.items[0], 0.2)
    assert b.page == 0 and " ".join(b.lines(0.3)).startswith(" ".join(first))


def test_she_hears_then_thinks_then_goes():
    b = ink.Bubble(1.0)
    b.update(one({"kind": "say", "state": "heard", "turn": 1, "id": "say", "ttl": 9}), 0.0)
    img, *_rest, moving = b.frame(0.3, (400, 400), ONE)
    assert moving and img.width < 200
    b.update(None, 1.0)
    assert b.frame(1.05, (400, 400), ONE)[0] is not None
    assert b.frame(1.6, (400, 400), ONE)[0] is None and not b.active


# ------------------------------------------------------------------ the window
class Win:
    def __init__(self, mouse=(600, 500)):
        self.mouse, self.shown, self.painted = mouse, {}, {}

    def style(self, h): pass
    def exclude_from_capture(self, h): return True
    def show(self, h, v): self.shown[h] = v
    def topmost(self, h): pass
    def cursor_pos(self): return self.mouse
    def update_layered(self, h, img, x, y): self.painted[h] = (img.size, x, y); return True


def hud(win, rect=(0, 0, SW, SH)):
    n = iter(range(1, 99))
    w = window.HudWindow(HudModel(), queue.Queue(), win32=win, root=object(), rect=rect,
                         make_slot=lambda root: (SimpleNamespace(destroy=lambda: None), next(n)))
    return w


def run(w, monkeypatch, start, seconds):
    t = start
    while t < start + seconds:
        monkeypatch.setattr(window.time, "monotonic", lambda t=t: t)
        w.tick()
        t += 1 / 60
    return t


def test_her_pointer_comes_to_yours_to_say_something_and_goes(monkeypatch):
    win = Win()
    w = hud(win)
    monkeypatch.setattr(window.time, "monotonic", lambda: 100.0)
    w.inbox.put({"kind": "say", "text": "Merhaba!", "turn": 1, "id": "say", "ttl": 3})
    now = run(w, monkeypatch, 100.0, 1.0)
    assert set(w.slots) == {window.POINTER_KEY, window.BUBBLE_KEY}
    assert w.pointer.end == (634, 530), "beside yours, not under it"
    win.mouse = (1700, 900)  # you went far away and stopped there
    now = run(w, monkeypatch, now, 1.0)
    assert math.dist(w.pointer.end, win.mouse) < 80
    run(w, monkeypatch, now, 3.0)
    assert not w.slots, "read: nothing is left"


def test_while_alice_live_is_open_her_pointer_stays_where_it_is(monkeypatch):
    from alice.reflex import observers

    assert window.LIVE_TITLE == observers.BAR_TITLE
    win = Win()
    win.open, win.live_open = True, lambda: win.open
    w = hud(win)
    now = run(w, monkeypatch, 100.0, 1.0)
    assert set(w.slots) == {window.POINTER_KEY} and w.pointer.name == "ALICE", "there before it has anything to do"
    w.inbox.put({"kind": "cursor", "x": 1200, "y": 300, "action": "click", "id": "computer", "ttl": 1.5, "name": "ALICE"})
    now = run(w, monkeypatch, now, 4.0)
    w.inbox.put({"kind": "say", "text": "Tıkladım.", "turn": 1, "id": "say", "ttl": 3})
    win.mouse = (100, 900)
    now = run(w, monkeypatch, now, 2.0)
    assert w.pointer.end == (1200, 300) and window.BUBBLE_KEY in w.slots, "it doesn't come to the user's to say it"
    now = run(w, monkeypatch, now, 4.0)
    before = dict(win.painted)
    monkeypatch.setattr(w.pointer, "frame", lambda now: pytest.fail("drawn again while it stands"))
    now = run(w, monkeypatch, now, 1.0)
    assert win.painted == before and window.POINTER_KEY in w.slots
    monkeypatch.undo()
    win.open = False
    run(w, monkeypatch, now, 2.0)
    assert not w.slots, "the bar is closed: hers goes with it"


def test_her_words_stand_at_what_she_points_at(monkeypatch):
    w = hud(Win())
    w.inbox.put({"kind": "cursor", "x": 1200, "y": 300, "action": "point", "id": "guide:pointer", "ttl": 5, "name": "ALICE"})
    w.inbox.put({"kind": "say", "text": "Şurada", "turn": 1, "id": "say", "ttl": 5})
    now = run(w, monkeypatch, 10.0, 1.0)
    assert w.pointer.end == (1200, 300) and w.pointer.name == "", "the words take the place of the name tag"
    w.inbox.put({"kind": "move", "id": "guide:pointer", "dx": 0, "dy": -80})
    now = run(w, monkeypatch, now, 1.0)
    assert w.pointer.end == (1200, 220)
    w.inbox.put({"kind": "clear", "id": "say"})
    run(w, monkeypatch, now, 1.0)
    assert w.pointer.name == "ALICE" and window.BUBBLE_KEY not in w.slots


def test_places_are_pixels_of_the_desktop_on_any_monitor(monkeypatch):
    win = Win(mouse=(2000, 100))
    w = hud(win, rect=(1920, 0, 1280, 720))
    w.inbox.put({"kind": "badge", "x": 2100, "y": 200, "text": "1", "id": "guide:1", "ttl": 5})
    run(w, monkeypatch, 5.0, 0.5)
    (size, x, y), = win.painted.values()
    assert (x + size[0] / 2, y + size[1] / 2) == pytest.approx((2100, 200), abs=1)


def test_nothing_is_painted_while_nothing_moves(monkeypatch):
    win = Win()
    w = hud(win)
    w.inbox.put({"kind": "say", "text": "Merhaba!", "turn": 1, "id": "say", "ttl": 30})
    now = run(w, monkeypatch, 10.0, 1.5)
    count = []
    win.update_layered = lambda *a: count.append(a) or True
    run(w, monkeypatch, now, 1.0)
    assert not count


def test_on_a_scaled_display_her_words_are_as_large_as_everything_else(monkeypatch):
    assert [style.scale_for(1080, c) for c in (1.0, 1.25, 1.5, 3.0)] == [1.0, 1.25, 1.5, 2.0]
    assert style.scale_for(1440, 1.25) == pytest.approx(4 / 3) and style.scale_for(2160, 1.5) == 2.0
    monkeypatch.setattr(style, "display_scale", lambda: 1.5)
    monkeypatch.setattr(style, "_chosen", 1.0)
    style.use_display_scale()
    assert style.scale_for(1080) == 1.5 and bubble().k == 1.0
