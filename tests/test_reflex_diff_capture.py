"""Event-driven screen diffing and incremental dirty-region perception (issue #1358)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from alice.reflex import diff_capture as dc
from alice.reflex import observers
from alice.reflex.observers import DesktopObserver
from alice.tools import computer, desktop


def page(text_at: dict[tuple[int, int], str] | None = None, size=(1280, 720)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for y in range(20, size[1] - 20, 40):
        d.text((30, y), f"Static line number {y}", fill="black")
    for (x, y), t in (text_at or {}).items():
        d.rectangle((x, y, x + 200, y + 60), fill="white")
        d.text((x + 10, y + 20), t, fill="black")
    return img


def compare(prev: Image.Image, cur: Image.Image) -> dc.Diff:
    cache = dc.TileCache()
    cache.update(prev)
    return cache.update(cur)


def test_dirty_regions_none_empty_and_one_box():
    a = page()
    assert compare(a, a.copy()).regions == []
    assert dc.TileCache().update(a).regions is None
    assert compare(a, a.resize((640, 360))).regions is None
    b = page({(600, 300): "changed"})
    regions = compare(a, b).regions
    assert regions and len(regions) == 1
    l, t, r, bt = regions[0]
    assert l <= 630 / 1280 < r and t <= 327 / 720 < bt and dc.area(regions) < 0.05  # the new text's place


def test_single_digit_change_is_seen():
    a, b = page({(100, 100): "Total 41"}), page({(100, 100): "Total 47"})
    assert compare(a, b).regions


def test_merge_tiles_joins_neighbours():
    boxes = dc.merge_tiles({(0, 0), (1, 0), (5, 5)}, (16, 9))
    assert boxes == [(0.0, 0.0, 2 / 16, 1 / 9), (5 / 16, 5 / 9, 6 / 16, 6 / 9)]
    assert dc.area(None) == 1.0 and dc.area([]) == 0.0


def test_tile_cache_skips_partial_and_full_reads():
    cache = dc.TileCache()
    calls: list[str] = []

    def full(img):
        calls.append("full")
        return [("Static", (0.0, 0.0, 0.2, 0.05)), ("Field", (0.45, 0.4, 0.6, 0.48))]

    def partial(img, old, regions):
        calls.append(f"partial {len(regions)}")
        keep = [ln for ln in old if not any(ln[1][0] < r[2] and r[0] < ln[1][2] and ln[1][1] < r[3] and r[1] < ln[1][3]
                                            for r in regions)]
        return keep + [("Field new", (0.45, 0.4, 0.6, 0.48))]

    a = page()
    lines, d = cache.read(a, full, partial, now=100.0)
    assert d.regions is None and calls == ["full"]
    lines, d = cache.read(a.copy(), full, partial, now=101.0)
    assert d.unchanged and calls == ["full"] and lines[0][0] == "Static"  # nothing changed: no OCR at all
    lines, d = cache.read(page({(600, 300): "x"}), full, partial, now=102.0)
    assert calls[-1] == "partial 1" and ("Static", (0.0, 0.0, 0.2, 0.05)) in lines  # untouched line kept as is
    cache.read(page({(600, 300): "x"}), full, partial, now=100.0 + dc.HEARTBEAT_SECONDS + 1)
    assert calls[-1] == "full"  # heartbeat
    cache.read(Image.new("RGB", (1280, 720), "black"), full, partial, now=200.0)
    assert calls[-1] == "full"  # most of the screen changed
    assert cache.stats == {"frames": 5, "skipped": 1, "partial": 1, "full": 3}


def test_five_step_flow_reocrs_only_the_dirty_field():
    """A 5-step flow where only a 200x60 text field changes: one full read, then only that field's region."""
    cache = dc.TileCache()
    read_boxes: list[tuple[float, float, float, float]] = []

    def full(img):
        return [("Static line number 20", (0.02, 0.02, 0.2, 0.05))]

    def partial(img, old, regions):
        read_boxes.extend(regions)
        return old

    frames = [page({(500, 330): f"value {n}"}) for n in range(5)]
    for n, f in enumerate(frames):
        lines, _d = cache.read(f, full, partial, now=10.0 + n)
        assert ("Static line number 20", (0.02, 0.02, 0.2, 0.05)) in lines  # unchanged elements keep their place
    assert cache.stats["full"] == 1 and cache.stats["partial"] == 4
    for r in read_boxes:  # every re-read region is around the field, a small part of the frame
        assert r[0] <= 500 / 1280 + 0.07 and r[2] >= 520 / 1280 and (r[2] - r[0]) * (r[3] - r[1]) < 0.06


def test_capture_and_diff_overhead_is_small_at_1440p():
    a = page(size=(2560, 1440))
    b = page({(800, 600): "changed"}, size=(2560, 1440))
    cache = dc.TileCache()
    cache.update(a)
    best = min(cache.update(b if n % 2 else a).ms for n in range(6))
    assert best < 60  # ~10 ms on a desktop CPU (issue target 15 ms); generous for loaded CI runners


# ------------------------------------------------------------------------------------------- settle
class Frames:
    def __init__(self, seq):
        self.seq = list(seq)
        self.grabs = 0

    def grab(self):
        self.grabs += 1
        img = self.seq.pop(0) if len(self.seq) > 1 else self.seq[0]
        return img


def fake_clock():
    t = [0.0]

    def clock():
        return t[0]

    def sleep(s):
        t[0] += s

    return clock, sleep


def menu_open(img: Image.Image) -> Image.Image:
    out = img.copy()
    ImageDraw.Draw(out).rectangle((400, 200, 800, 600), fill=(200, 200, 200))  # a menu: many tiles change
    return out


def test_settle_returns_right_after_the_change_stops():
    a = page()
    b = menu_open(a)
    clock, sleep = fake_clock()
    fr = Frames([a, a, b, b])
    out = dc.settle(fr.grab, max_wait=2.0, every=0.03, react=0.15, clock=clock, sleep=sleep)
    assert out["changed"] and out["frames"] == 4 and out["elapsed"] < 0.2


def test_settle_ends_after_the_reaction_window_when_nothing_happens():
    a = page()
    clock, sleep = fake_clock()
    out = dc.settle(Frames([a]).grab, max_wait=2.0, every=0.05, react=0.15, clock=clock, sleep=sleep)
    assert not out["changed"] and 0.15 <= out["elapsed"] < 0.25  # not the full 2 s


def test_settle_gives_up_at_max_wait_on_constant_motion_and_ignores_tiny_motion():
    clock, sleep = fake_clock()
    black, white = Image.new("RGB", (320, 180), "black"), Image.new("RGB", (320, 180), "white")
    out = dc.settle(Frames([black, white] * 50).grab, max_wait=0.5, every=0.05, clock=clock, sleep=sleep)
    assert out["changed"] and out["elapsed"] >= 0.5
    caret_on = page()
    caret_off = caret_on.copy()
    ImageDraw.Draw(caret_off).line((640, 360, 640, 372), fill="black")  # a blinking caret
    clock, sleep = fake_clock()
    out = dc.settle(Frames([caret_on, caret_off] * 50).grab, max_wait=2.0, every=0.05, react=0.15, clock=clock,
                    sleep=sleep)
    assert out["elapsed"] < 0.3


def test_settle_uses_the_event_wait_and_stops_on_abort():
    waited: list[float] = []
    a = page()
    b = menu_open(a)
    clock, sleep = fake_clock()

    def event(timeout):
        waited.append(timeout)
        sleep(0.001)  # an OS change event woke it almost at once
        return True

    out = dc.settle(Frames([a, b, b]).grab, max_wait=1.0, every=0.1, clock=clock, sleep=sleep, event=event)
    assert waited and out["changed"] and out["elapsed"] < 0.01
    out = dc.settle(Frames([a, b, a, b]).grab, max_wait=1.0, every=0.1, clock=clock, sleep=sleep,
                    aborted=lambda: True)
    assert out["frames"] == 1
    assert dc.settle(lambda: None)["frames"] == 0


# ------------------------------------------------------------------------------------------- the observer
RAW = [{"id": 1, "role": "Edit", "name": "Name", "auto_id": "", "value": "", "enabled": True,
        "rect": (150, 70, 250, 90)},
       {"id": 2, "role": "Button", "name": "Save", "auto_id": "", "value": "", "enabled": True,
        "rect": (200, 100, 260, 120)}]


@pytest.fixture
def obs_fakes(monkeypatch):
    state = SimpleNamespace(frame=page(size=(400, 200)), collects=0, ocrs=[])

    def collect(ctx, title, limit, hwnd):
        state.collects += 1
        return "Form", RAW

    def ocr(img):
        state.ocrs.append(img.size)
        return [("Hello", (0.1, 0.1, 0.3, 0.2))]

    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    monkeypatch.setattr(desktop, "collect_ui_elements", collect)
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: None)
    monkeypatch.setattr(observers, "ocr_available", lambda: (True, ""))
    monkeypatch.setattr(observers, "ocr_image", ocr)
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    monkeypatch.setattr(observers, "foreground_title", lambda: "Form")
    obs = DesktopObserver(ctx=None, window_title="Form", goal="fill the form")

    def snap(hwnd=0):
        obs._rect = (100, 50, 400, 200)
        return state.frame

    monkeypatch.setattr(obs, "snapshot", snap)
    monkeypatch.setattr(obs, "_target_hwnd", lambda: 0)
    monkeypatch.setattr(obs, "_window", lambda: 0)
    return obs, state


def test_unchanged_frame_skips_ocr_and_the_tree_walk(obs_fakes):
    obs, state = obs_fakes
    first = obs.screen()
    assert state.collects == 1 and len(state.ocrs) == 1
    again = obs.screen()
    assert state.collects == 1 and len(state.ocrs) == 1  # identical pixels, no action: nothing read again
    assert [i.label for i in again.items] == [i.label for i in first.items] and obs.last_diff.unchanged


def test_an_action_forces_a_new_tree_walk_even_on_identical_pixels(obs_fakes, monkeypatch):
    obs, state = obs_fakes
    obs.screen()
    monkeypatch.setattr(computer, "_pyautogui", lambda: SimpleNamespace(scroll=lambda n: None, moveTo=lambda x, y: None))
    obs.act("scroll_down")
    obs.screen()
    assert state.collects == 2 and len(state.ocrs) == 1  # the tree is re-read; the unchanged pixels need no OCR


def test_changed_region_is_reread_only(obs_fakes):
    obs, state = obs_fakes
    obs.screen()
    state.frame = page({(150, 60): "typed"}, size=(400, 200))
    obs.screen()
    assert state.collects == 2 and len(state.ocrs) == 2
    w, h = state.ocrs[-1]
    assert w < 400 and h < 200  # only a crop of the dirty region went to OCR


def test_wait_settled_uses_frames_or_says_it_cannot(obs_fakes, monkeypatch):
    obs, state = obs_fakes
    out = obs.wait_settled(0.3)
    assert out is not None and not out["changed"]
    monkeypatch.setattr(obs, "snapshot", lambda hwnd=0: None)
    assert obs.wait_settled(0.3) is None


def test_screen_agent_settles_through_the_observer_and_falls_back_to_sleep(monkeypatch):
    from alice.reflex import agent as agent_mod
    from alice.reflex.agent import ScreenAgent

    slept: list[float] = []
    monkeypatch.setattr(agent_mod, "abortable_sleep", lambda s, *a: slept.append(s) or False)
    with_wait = SimpleNamespace(wait_settled=lambda m: {"elapsed": 0.01, "changed": True, "frames": 2})
    assert ScreenAgent(with_wait, None, settle=0.4)._settle_after_action() is False and slept == []
    no_frames = SimpleNamespace(wait_settled=lambda m: None)
    ScreenAgent(no_frames, None, settle=0.4)._settle_after_action()
    assert slept == [0.4]

    def broken(m):
        raise OSError("capture failed")

    ScreenAgent(SimpleNamespace(wait_settled=broken), None, settle=0.4)._settle_after_action()
    assert slept == [0.4, 0.4]
    t0 = time.monotonic()
    assert ScreenAgent(SimpleNamespace(), None, settle=0)._settle_after_action() is False
    assert time.monotonic() - t0 < 0.05
