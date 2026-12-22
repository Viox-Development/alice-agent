"""Missile vision outside the recognisers already tested: the watcher thread, the region and sample commands,
screen capture and the saved-image test. The screen, OCR and hotkeys are faked; tests that build pixel arrays need
numpy and skip without it."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice.sims import vision
from alice.sims.vision import Confirmer, Detection, MissileWatcher, TextDetection


def needs_numpy():
    return pytest.importorskip("numpy")


# ---------------------------------------------------------------- small helpers


def test_samples_dir_is_under_alice_home(isolated_home):
    assert vision.samples_dir() == Path(isolated_home) / "vision"


@pytest.mark.parametrize("value, expected", [
    ([10, 20, 30, 40], (10, 20, 30, 40)),
    (("1", "2", "8", "8"), (1, 2, 8, 8)),
    ([1, 2, 7, 40], None),          # too narrow to hold the RWR circle
    ([1, 2, 40, 7], None),
    ([1, "x", 30, 40], None),
    ([1, None, 30, 40], None),
    ([1, 2, 3], None),
    ("10,20,30,40", None),
    (None, None),
])
def test_region_of(value, expected):
    assert vision.region_of({"vision_region": value}) == expected


def test_default_region_scales_with_screen_height():
    assert vision.default_region(1080) == vision.WT_REGION_1080
    assert vision.default_region(2160) == tuple(2 * v for v in vision.WT_REGION_1080)
    assert vision.default_region(720) == (40, 253, 170, 190)


def test_plain_and_like_cope_with_turkish_reading_mistakes():
    assert vision._plain("launşh") == "LAUNSH"
    assert vision._plain("MSü") == "MSU"
    assert vision._like("LAUNSH", "LAUNCH")
    assert vision._like("XXTRACKXX", "TRACK")
    assert not vision._like("HELLO", "LAUNCH")
    assert vision._like("LA", "LAUNCH") is False


def test_confirmer_lets_a_warning_go_after_the_hold():
    c = Confirmer(confirm=1, window=1, hold=1.0)
    d = Detection(4, 20)
    assert c.feed(d, 0.0) is d
    assert c.feed(None, 0.5) is d       # still held
    assert c.feed(None, 1.6) is None    # gone after the hold


# ---------------------------------------------------------------- watcher


def watcher(grab=lambda region: object(), **cfg) -> MissileWatcher:
    return MissileWatcher((0, 0, 50, 50), {"confirm": 1, "window": 1, "hold": 1.0, **cfg}, grab=grab)


def test_capture_errors_are_counted_and_report_nothing():
    def broken(region):
        raise OSError("screen locked")

    w = watcher(broken)
    assert w.step(0.0) is None and w.step(0.1) is None
    assert w.errors == 2 and w.contacts() == []


def test_text_method_reports_a_lock_without_a_missile(monkeypatch):
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: TextDetection(clock=3, launch=False, track=True))
    w = watcher()
    assert w.step(0.0) is None
    assert w.contacts() == [{"id": "vision", "name": "", "kind": "radar", "clock": 3, "lock": True,
                             "missile": False, "dist_m": None, "vision": True}]


def test_text_method_reports_a_launch(monkeypatch):
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: TextDetection(clock=None, launch=True, track=True))
    w = watcher()
    assert w.step(0.0) is not None
    [c] = w.contacts()
    assert c["missile"] is True and c["clock"] is None


def test_text_method_with_nothing_on_screen(monkeypatch):
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: None)
    w = watcher()
    assert w.step(0.0) is None and w.contacts() == []


def test_red_method_uses_the_marker_detector(monkeypatch):
    seen: list[Any] = []
    monkeypatch.setattr(vision, "detect", lambda frame, cfg: seen.append(cfg["method"]) or Detection(8, 30))
    monkeypatch.setattr(vision, "read_rwr", lambda *a: pytest.fail("text reader used"))
    w = watcher(method="red")
    assert w.step(0.0) == Detection(8, 30) and seen == ["red"]
    assert w.contacts()[0]["clock"] == 8


def wait_for(cond, timeout=5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_poke_starts_one_capture_thread_and_stop_ends_it(monkeypatch):
    grabs: list[float] = []
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: TextDetection(clock=2, launch=True, track=False))
    w = watcher(lambda region: grabs.append(time.monotonic()), fps=50.0)
    w.poke()
    thread = w._thread
    assert thread is not None and thread.name == "alice-missile-vision"
    w.poke()
    assert w._thread is thread
    assert wait_for(lambda: len(grabs) >= 3)
    assert wait_for(lambda: w.contacts() != [])
    w.stop()
    thread.join(5)
    assert not thread.is_alive()


@pytest.fixture
def clock(monkeypatch):
    """The watcher's time stands still until the test moves it: with the real one and a short IDLE_AFTER, a capture
    thread that a loaded machine started late was idle before its first picture."""
    c = SimpleNamespace(now=100.0)
    monkeypatch.setattr(vision, "time", SimpleNamespace(monotonic=lambda: c.now))
    return c


def test_capture_pauses_when_flight_data_stops(monkeypatch, clock):
    grabs: list[float] = []
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: TextDetection(clock=2, launch=True, track=False))
    w = watcher(lambda region: grabs.append(clock.now), fps=50.0, hold=60.0)
    w.poke()
    assert wait_for(lambda: w.contacts() != [])
    clock.now += vision.IDLE_AFTER - 0.1
    count = len(grabs)
    assert wait_for(lambda: len(grabs) > count + 1) and w.contacts() != []  # not that long yet
    clock.now += 0.2
    assert wait_for(lambda: w.contacts() == [])   # idle: the warning is dropped and capture stops
    count = len(grabs)
    time.sleep(0.15)
    assert len(grabs) == count
    w.poke()                                       # flight again: capture resumes on the same thread
    assert wait_for(lambda: len(grabs) > count)
    w.stop()
    assert w._thread is not None
    w._thread.join(5)
    assert not w._thread.is_alive()


def test_a_radar_lock_goes_with_the_flight_data_too(monkeypatch, clock):
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: TextDetection(clock=2, launch=False, track=True))
    w = watcher(lambda region: None, fps=50.0, hold=60.0)
    w.poke()
    assert wait_for(lambda: w.contacts() != []) and w.contacts()[0]["missile"] is False
    clock.now += vision.IDLE_AFTER + 1
    assert wait_for(lambda: w.contacts() == [])
    w.stop()


def test_flight_data_that_comes_just_as_capture_pauses_is_not_missed(monkeypatch, clock):
    monkeypatch.setattr(vision, "read_rwr", lambda frame, cfg: None)
    grabs: list[float] = []
    w = watcher(lambda region: grabs.append(clock.now), fps=50.0)
    clear, late = w._wake.clear, [1]

    def clear_after_a_poke():
        if late and clock.now > 100:
            late.clear()
            w.poke()
        clear()

    monkeypatch.setattr(w._wake, "clear", clear_after_a_poke)
    w.poke()
    assert wait_for(lambda: grabs)
    clock.now += vision.IDLE_AFTER + 1
    assert wait_for(lambda: clock.now in grabs, timeout=2.0)  # not after the 5 s an idle watcher waits
    w.stop()


# ---------------------------------------------------------------- vision command


@pytest.fixture
def cmd(monkeypatch):
    import alice.config

    state: dict[str, Any] = {"sims": {}, "set": [], "marked": [], "tested": []}
    monkeypatch.setattr(alice.config, "load_config", lambda: SimpleNamespace(data={"sims": state["sims"]}))
    monkeypatch.setattr(alice.config, "set_config_value", lambda *a: state["set"].append(a))

    def save_marked(region, out):
        state["marked"].append((region, out))
        return out

    def files(paths, region, cfg):
        state["tested"].append((paths, region, cfg))
        return [f"{p.name}: ok" for p in paths]

    monkeypatch.setattr(vision, "save_marked", save_marked)
    monkeypatch.setattr(vision, "test_files", files)
    monkeypatch.setattr(vision, "record", lambda cfg: state.setdefault("recorded", cfg) and 7)
    return state


def test_region_command_saves_and_marks(cmd, capsys):
    assert vision.vision_cmd(["region", "10", "20", "300", "200"]) == 0
    assert cmd["set"] == [("sims", "vision_region", [10, 20, 300, 200])]
    assert cmd["marked"] == [((10, 20, 300, 200), vision.samples_dir() / "bolge.png")]
    assert "[10, 20, 300, 200]" in capsys.readouterr().out


def test_region_command_needs_numbers(cmd, capsys):
    assert vision.vision_cmd(["region", "10", "x", "300", "200"]) == 2
    assert cmd["set"] == [] and "usage: alice vision region" in capsys.readouterr().out


def test_show_needs_a_region(cmd, capsys):
    assert vision.vision_cmd(["show"]) == 2
    assert "no region set" in capsys.readouterr().out


def test_show_marks_the_saved_region(cmd, capsys):
    cmd["sims"]["vision_region"] = [5, 6, 100, 90]
    assert vision.vision_cmd(["show"]) == 0
    assert cmd["marked"][0][0] == (5, 6, 100, 90)
    assert "bolge.png" in capsys.readouterr().out


def test_record_gets_the_merged_settings(cmd):
    cmd["sims"]["vision"] = {"fps": 3.0}
    assert vision.vision_cmd(["record"]) == 7
    assert cmd["recorded"]["fps"] == 3.0 and cmd["recorded"]["method"] == "text"


def test_test_command_expands_a_folder(cmd, capsys, tmp_path):
    for name in ("b.png", "a.png", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    cmd["sims"]["vision_region"] = [1, 2, 30, 40]
    assert vision.vision_cmd(["test", str(tmp_path)]) == 0
    paths, region, _cfg = cmd["tested"][0]
    assert [p.name for p in paths] == ["a.png", "b.png"] and region == (1, 2, 30, 40)
    assert capsys.readouterr().out.splitlines() == ["a.png: ok", "b.png: ok"]


def test_test_command_with_files(cmd, tmp_path):
    files = [str(tmp_path / "x.png"), str(tmp_path / "y.png")]
    assert vision.vision_cmd(["test", *files]) == 0
    assert [p.name for p in cmd["tested"][0][0]] == ["x.png", "y.png"]


@pytest.mark.parametrize("argv", [[], ["test"], ["region", "1", "2"], ["nope"]])
def test_unknown_use_prints_the_help(cmd, capsys, argv):
    assert vision.vision_cmd(argv) == 2
    assert "alice vision region" in capsys.readouterr().out


# ---------------------------------------------------------------- record


class Keys:
    made: list["Keys"] = []

    def __init__(self, mapping, ok=True):
        self.mapping, self.ok, self.stopped = mapping, ok, False
        Keys.made.append(self)

    def start(self):
        return self.ok

    def stop(self):
        self.stopped = True


@pytest.fixture
def hotkeys(monkeypatch):
    import alice.hotkeys

    Keys.made = []
    monkeypatch.setattr(alice.hotkeys, "WinHotkeys", Keys)
    return Keys


def test_record_stops_when_the_shortcuts_are_taken(monkeypatch, hotkeys, capsys):
    import alice.hotkeys

    monkeypatch.setattr(alice.hotkeys, "WinHotkeys", lambda mapping: Keys(mapping, ok=False))
    assert vision.record({}, seconds=0) == 1
    assert "could not take the shortcuts" in capsys.readouterr().out


def test_record_waits_then_releases_the_shortcuts(hotkeys, capsys):
    assert vision.record({}, seconds=0) == 0
    [k] = hotkeys.made
    assert set(k.mapping) == {"<ctrl>+<alt>+m", "<ctrl>+<alt>+n"} and k.stopped
    assert vision.samples_dir().is_dir()


def test_record_ends_early_on_ctrl_c(monkeypatch, hotkeys):
    def interrupted(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(vision.time, "sleep", interrupted)
    assert vision.record({}, seconds=10) == 0
    assert hotkeys.made[0].stopped


def test_record_shortcuts_save_labelled_samples(monkeypatch, hotkeys, capsys):
    np = needs_numpy()
    monkeypatch.setattr(vision, "_full_screenshot", lambda: (np.zeros((6, 8, 3), dtype=np.uint8), (0, 0)))
    vision.record({}, seconds=0)
    k = hotkeys.made[0]
    k.mapping["<ctrl>+<alt>+m"]()
    k.mapping["<ctrl>+<alt>+n"]()
    names = sorted(p.name for p in vision.samples_dir().glob("*.png"))
    assert len(names) == 2 and names[0].startswith("clear-") and names[1].startswith("missile-")
    assert capsys.readouterr().out.count("saved: ") == 2


# ---------------------------------------------------------------- screen capture and images


class Shot:
    def __init__(self, np, h, w):
        self.h, self.w = h, w
        bgra = np.zeros((h, w, 4), dtype=np.uint8)
        bgra[..., 0], bgra[..., 1], bgra[..., 2] = 10, 20, 30   # B, G, R
        self.bgra = bgra.tobytes()
        self.array = bgra

    def __array__(self, dtype=None, copy=None):
        return self.array


class Sct:
    def __init__(self, np):
        self.np, self.grabs = np, []
        self.monitors = [{"left": -100, "top": 0, "width": 8, "height": 6}]

    def grab(self, box):
        self.grabs.append(box)
        return Shot(self.np, box.get("height", 6), box.get("width", 8))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def screen(monkeypatch):
    np = needs_numpy()
    import alice.tools.computer
    import alice.tools.imaging

    opened: list[Sct] = []

    def open_capture():
        s = Sct(np)
        opened.append(s)
        return s

    monkeypatch.setattr(alice.tools.imaging, "screen_capture", open_capture)
    monkeypatch.setattr(alice.tools.computer, "_dpi_aware", lambda: None)
    monkeypatch.setattr(vision, "_local", threading.local())
    return opened


def test_grab_region_reuses_one_capture_and_returns_rgb(screen):
    a = vision.grab_region((3, 4, 5, 2))
    b = vision.grab_region((0, 0, 5, 2))
    assert len(screen) == 1
    assert screen[0].grabs == [{"left": 3, "top": 4, "width": 5, "height": 2},
                               {"left": 0, "top": 0, "width": 5, "height": 2}]
    assert a.shape == (2, 5, 3) and list(a[0, 0]) == [30, 20, 10] and b.shape == (2, 5, 3)


def test_full_screenshot_gives_rgb_and_the_monitor_origin(screen):
    rgb, origin = vision._full_screenshot()
    assert origin == (-100, 0) and rgb.shape == (6, 8, 3) and list(rgb[0, 0]) == [30, 20, 10]


def test_save_marked_draws_a_green_frame(monkeypatch, tmp_path):
    np = needs_numpy()
    from PIL import Image

    monkeypatch.setattr(vision, "_full_screenshot", lambda: (np.zeros((60, 80, 3), dtype=np.uint8), (10, 0)))
    out = vision.save_marked((20, 10, 30, 20), tmp_path / "deep" / "bolge.png")
    img = Image.open(out).convert("RGB")
    assert img.getpixel((10, 10)) == (0, 255, 0)   # region x 20 on a screen that starts at x 10
    assert img.getpixel((5, 40)) == (0, 0, 0)


def write_png(np, path: Path, shape, red_at=None):
    from PIL import Image

    a = np.zeros(shape, dtype=np.uint8)
    if red_at is not None:
        y, x = red_at
        a[y:y + 5, x:x + 5] = (255, 0, 0)
    Image.fromarray(a).save(path)
    return path


def test_saved_images_are_checked_with_the_red_detector(tmp_path):
    np = needs_numpy()
    hit = write_png(np, tmp_path / "hit.png", (40, 40, 3), red_at=(18, 32))   # right of centre: 3 o'clock
    miss = write_png(np, tmp_path / "miss.png", (40, 40, 3))
    lines = vision.test_files([hit, miss], None, {**vision.DEFAULTS, "method": "red"})
    assert lines == ["hit.png: mark found, 3 o'clock (25 pixels)", "miss.png: no mark"]


def test_a_full_screenshot_is_cropped_to_the_region(tmp_path):
    np = needs_numpy()
    shot = write_png(np, tmp_path / "full.png", (100, 120, 3), red_at=(57, 92))  # inside the region, right side
    stray = write_png(np, tmp_path / "small.png", (40, 40, 3), red_at=(2, 18))  # smaller than the region: kept
    lines = vision.test_files([shot, stray], (60, 40, 40, 40), {**vision.DEFAULTS, "method": "red"})
    assert lines == ["full.png: mark found, 3 o'clock (25 pixels)", "small.png: mark found, 12 o'clock (25 pixels)"]


def test_read_rwr_reads_the_masked_region_with_ocr(monkeypatch):
    np = needs_numpy()
    import alice.reflex.perceive as perceive

    seen: list[Any] = []

    def ocr_words(img):
        seen.append(img.size)
        return [("LAUNCH", (20, 10, 40, 10)), ("MSL", (142, 148, 20, 10))]  # upscaled coordinates

    monkeypatch.setattr(perceive, "ocr_words", ocr_words)
    t = vision.read_rwr(np.zeros((100, 100, 3), dtype=np.uint8))
    assert seen == [(200, 200)]
    assert t is not None and t.launch and not t.track and t.clock == 4
