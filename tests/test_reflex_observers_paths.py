"""Reflex observers: the actions of both observers, the desktop screen's fallbacks and the Windows capture.

Nothing touches the real screen, mouse, keyboard or browser: sys.platform is faked where needed, and user32,
pyautogui, the screen capture, the accessibility tree and the Playwright page are fakes that record calls."""

from __future__ import annotations

import ctypes
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.reflex import observers
from alice.reflex.observers import BrowserObserver, DesktopObserver, foreground_title, is_phantom_tab
from alice.reflex.perceive import Item
from alice.tools import browser, computer, desktop
from alice.tools.base import ToolError


@pytest.fixture(autouse=True)
def windows_notch(monkeypatch):
    """One notch of the wheel is 120 on Windows and 1 elsewhere; these tests say it the same on every system."""
    monkeypatch.setattr("alice.tools.computer.notch", lambda: 120)


def test_a_phantom_tab_without_a_position_is_kept():
    assert is_phantom_tab("Button", "New tab", None, [(0, 0, 800, 600)]) is False


def test_foreground_title_reads_the_foreground_window(monkeypatch):
    calls = []

    def get_text(hwnd, buf, n):
        calls.append((hwnd, n))
        buf.value = "Untitled - Notepad"
        return len(buf.value)

    user32 = SimpleNamespace(GetForegroundWindow=lambda: 77, GetWindowTextW=get_text)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    assert foreground_title() == "Untitled - Notepad" and calls == [(77, 512)]
    monkeypatch.setattr(sys, "platform", "linux")
    assert foreground_title() == ""


# ------------------------------------------------------------- BrowserObserver.act


class Recorder:
    """Any attribute is a callable that records (name, args, kwargs) in a shared log."""

    def __init__(self, log, prefix):
        self._log, self._prefix = log, prefix

    def __getattr__(self, name):
        def call(*a, **k):
            self._log.append((f"{self._prefix}.{name}", a, k))

        return call


class ActPage:
    def __init__(self, log, viewport=(1000, 500)):
        self.log = log
        self.keyboard = Recorder(log, "keyboard")
        self.mouse = Recorder(log, "mouse")
        self.viewport_size = {"width": viewport[0], "height": viewport[1]} if viewport else None

    def wait_for_timeout(self, ms):
        self.log.append(("wait", ms))

    def evaluate(self, js):
        self.log.append(("evaluate", js))
        return {"width": 200, "height": 100}

    def go_back(self, **kw):
        self.log.append(("back", kw))


class ActBrowser:
    attached = False

    def __init__(self, page):
        self.page = page

    def locator(self, ref):
        return Recorder(self.page.log, f"loc{ref}")


@pytest.fixture
def web(monkeypatch):
    log: list = []
    page = ActPage(log)
    monkeypatch.setattr(browser, "get_browser", lambda ctx: ActBrowser(page))
    monkeypatch.setattr(browser, "mark_on_hud", lambda b, loc, label: log.append(("hud", label)))
    return BrowserObserver(ctx=None), log, page


def el(ref, label="OK"):
    return Item("", "dom", "button", label, None, "", False, ref=ref)


def test_browser_act_clicks_types_and_drags_by_element(web):
    obs, log, _page = web
    obs.act("click", el(1))
    assert ("loc1.click", (), {"timeout": 8000}) in log and ("hud", "clicking") in log
    log.clear()
    obs.act("double_click", el(2))
    obs.act("right_click", el(3))
    obs.act("type_text", el(4), text="hello")
    obs.act("drag", el(5), drop=el(6))
    names = [e[0] for e in log if isinstance(e[0], str) and e[0].startswith("loc")]
    # Post-action verification (#1362): after fill() the field's value is read back (input_value) before moving on.
    assert [n for n in names if n != "loc4.input_value"] == ["loc2.dblclick", "loc3.click", "loc4.fill", "loc5.drag_to"]
    assert names.count("loc4.input_value") == 1
    assert ("loc3.click", (), {"button": "right", "timeout": 8000}) in log
    assert ("loc4.fill", ("hello",), {"timeout": 8000}) in log
    assert not any(e[0] == "loc4.press" for e in log)  # type_text never submits by itself


def test_browser_act_keys_scroll_and_wait(web):
    obs, log, _page = web
    obs.act("press_key", keys="ctrl+s")
    obs.act("type_keys", text="abc")
    obs.hold_seconds = 0.06
    obs.act("hold_key", keys="shift+right")
    obs.act("scroll_down")
    obs.act("scroll_up")
    obs.act("wait")
    keys = [(e[0], e[1]) for e in log if e[0].startswith(("keyboard", "mouse"))]
    assert keys == [("keyboard.press", ("Control+s",)), ("keyboard.type", ("abc",)),
                    ("keyboard.down", ("Shift",)), ("keyboard.down", ("ArrowRight",)),
                    ("keyboard.up", ("ArrowRight",)), ("keyboard.up", ("Shift",)),  # released in reverse order
                    ("mouse.wheel", (0, 700)), ("mouse.wheel", (0, -700))]
    # the hold is a series of short waits (not one 500 ms sleep) so the kill switch lifts the keys within 50 ms (#1378)
    down = log.index(("keyboard.down", ("Shift",), {}))
    up = log.index(("keyboard.up", ("ArrowRight",), {}))
    slices = [e[1] for e in log[down:up] if e[0] == "wait"]
    assert slices and all(ms == 20 for ms in slices)
    assert ("wait", int(observers.WAIT_SECONDS * 1000)) in log


@pytest.mark.parametrize("action", ["click", "double_click", "right_click", "type_text", "drag"])
def test_browser_act_needs_an_element(web, action):
    with pytest.raises(ValueError, match="needs an element"):
        web[0].act(action)


def test_browser_act_rejects_a_drag_without_a_target_and_an_unknown_action(web):
    obs, _log, _page = web
    with pytest.raises(ValueError, match="target element"):
        obs.act("drag", el(1))
    with pytest.raises(ValueError, match="^unknown action: fly$"):  # model-facing: English, was "bilinmeyen eylem"
        obs.act("fly")


def test_browser_clicks_and_drags_at_image_fractions(web):
    obs, log, page = web
    obs.click_at(0.5, 0.25)
    assert ("mouse.click", (500.0, 125.0), {}) in log
    page.viewport_size = None  # an attached browser may not know its viewport: it is measured on the page
    log.clear()
    obs.drag_at(0.0, 0.0, 1.0, 1.0)
    assert [e for e in log if e[0].startswith(("mouse", "evaluate"))] == [
        ("evaluate", "({width: innerWidth, height: innerHeight})"), ("mouse.move", (0.0, 0.0), {}),
        ("mouse.down", (), {}), ("mouse.move", (200.0, 100.0), {"steps": 12}), ("mouse.up", (), {})]
    obs.back()
    obs.press_enter()
    assert ("back", {"wait_until": "domcontentloaded"}) in log and ("keyboard.press", ("Enter",), {}) in log


# ------------------------------------------------------------ DesktopObserver.act


@pytest.fixture
def pc(monkeypatch):
    """A desktop observer with a known window position and recording fakes for every way it acts."""
    log: list = []
    pg = Recorder(log, "pg")
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "press_keys_game", lambda keys, seconds=None: log.append(("game", keys, seconds)))
    monkeypatch.setattr(computer, "type_text", lambda text: log.append(("type", text)))
    monkeypatch.setattr(computer, "press_keys", lambda keys: log.append(("keys", keys)))
    monkeypatch.setattr(desktop, "ui_act", lambda ctx, ref, action, text=None: log.append(("ui", ref, action, text)))
    from alice.hud import views

    monkeypatch.setattr(views, "click_target", lambda x, y, kind: log.append(("hud", x, y, kind)))
    monkeypatch.setattr(observers.time, "sleep", lambda s: log.append(("sleep", s)))
    obs = DesktopObserver(ctx=None, window_title="Untitled - Notepad")
    obs._rect = (100, 50, 200, 100)
    return obs, log


def spot(source="ocr", ref=None, editable=False, center=(0.5, 0.5)):
    rect = None if center is None else (center[0], center[1], center[0], center[1])
    return Item("", source, "Button", "OK", rect, "", editable, ref=ref)


def test_desktop_act_clicks_through_accessibility_or_at_the_spot(pc):
    obs, log = pc
    obs.act("click", spot("ax", ref=9))
    obs.act("click", spot())
    obs.act("double_click", spot())
    obs.act("right_click", spot())
    assert [e for e in log if e[0] != "hud"] == [("ui", 9, "click", None), ("pg.click", (200, 100), {}),
                                                 ("pg.doubleClick", (200, 100), {}), ("pg.rightClick", (200, 100), {})]
    assert ("hud", 200, 100, "click") in log  # the spot is shown on the HUD before acting


def test_desktop_act_types_into_a_field_or_clicks_then_types(pc):
    obs, log = pc
    obs.act("type_text", spot("ax", ref=4, editable=True), text="1-10")
    obs.act("type_text", spot(), text="hi")
    assert [e for e in log if e[0] != "hud"] == [("ui", 4, "set_text", "1-10"), ("pg.click", (200, 100), {}),
                                                 ("sleep", 0.15), ("type", "hi")]
    assert ("hud", 200, 100, "type") in log


def test_desktop_act_keys_drag_scroll_and_wait(pc):
    obs, log = pc
    obs.act("press_key", keys="enter")
    obs.act("type_keys", text="2+2=")
    obs.hold_seconds = 2.0
    obs.act("hold_key", keys="w")
    obs.act("drag", spot(center=(0.0, 0.0)), drop=spot(center=(1.0, 1.0)))
    obs.act("scroll_down")
    obs.act("wait")
    assert [e for e in log if e[0] != "hud"] == [
        ("game", "enter", None), ("type", "2+2="), ("game", "w", 2.0), ("pg.moveTo", (100, 50), {}),
        ("pg.dragTo", (300, 150), {"duration": 0.5, "button": "left"}), ("pg.moveTo", (200, 100), {}),
        ("pg.scroll", (-600,), {}), ("sleep", observers.WAIT_SECONDS)]


def test_desktop_scroll_up_without_a_window_position(pc):
    obs, log = pc
    obs._rect = None
    obs.act("scroll_up")
    assert log == [("pg.scroll", (600,), {})]


def test_desktop_act_refuses_what_it_cannot_do(pc):
    obs, log = pc
    with pytest.raises(ValueError, match="needs an element"):
        obs.act("click")
    with pytest.raises(ValueError, match="target element"):
        obs.act("drag", spot())
    with pytest.raises(ValueError, match="^unknown action: fly$"):
        obs.act("fly")
    with pytest.raises(ValueError, match="position of 'OK' is unknown"):
        obs.act("double_click", spot(center=None))
    assert not any(e[0].startswith("pg.") for e in log)


def test_desktop_frame_skips_a_spot_it_cannot_place(pc):
    obs, log = pc
    obs._rect = None
    obs._frame(spot(), "click")
    assert log == []


def test_desktop_clicks_and_drags_at_image_fractions(pc):
    obs, log = pc
    obs.click_at(0.5, 0.5)
    obs.drag_at(0.0, 0.0, 1.0, 1.0)
    assert log == [("pg.click", (200, 100), {}), ("pg.moveTo", (100, 50), {}),
                   ("pg.dragTo", (300, 150), {"duration": 0.5, "button": "left"})]
    obs._rect = None
    for call in (lambda: obs.click_at(0.1, 0.1), lambda: obs.drag_at(0, 0, 1, 1)):
        with pytest.raises(RuntimeError, match="screenshot must be taken first"):
            call()


def test_desktop_click_type_scroll_back_and_enter_by_id(pc):
    obs, log = pc
    obs.click(3)
    obs.type(4, "hi", submit=True)
    obs.type(5, "x", submit=False)
    obs.scroll(True)
    obs.back()
    obs.press_enter()
    assert log == [("ui", 3, "click", None), ("ui", 4, "set_text", "hi"), ("keys", "enter"),
                   ("ui", 5, "set_text", "x"), ("pg.scroll", (-600,), {}), ("keys", "alt+left"), ("keys", "enter")]


def test_desktop_frac_drops_rects_outside_the_window_and_clips_the_rest():
    obs = DesktopObserver(ctx=None, window_title="w")
    assert obs._frac((0, 0, 10, 10)) is None  # no screenshot yet
    obs._rect = (100, 100, 100, 100)
    assert obs._frac((0, 0, 50, 50)) is None and obs._frac((300, 300, 400, 400)) is None
    assert obs._frac((50, 150, 150, 250)) == (0.0, 0.5, 0.5, 1.0)


# ---------------------------------------------------------- DesktopObserver.screen


RAW = [
    {"id": 1, "role": "Button", "name": "Save", "auto_id": "", "enabled": True, "value": "", "rect": (110, 60, 150, 80)},
    {"id": 2, "role": "Document", "name": "", "auto_id": "view_1055", "enabled": True, "value": "", "rect": None},
    {"id": 3, "role": "Edit", "name": "", "auto_id": "text", "enabled": True, "value": "", "rect": (100, 90, 300, 150)},
]


@pytest.fixture
def screen_fakes(monkeypatch):
    state = SimpleNamespace(focus_error=None, collect_fails=0, ocr_error=None, unpark_error=None, calls=[])

    def focus(title):
        state.calls.append(("focus", title))
        if state.focus_error:
            raise state.focus_error

    def collect(ctx, title, limit, hwnd):
        state.calls.append(("collect", title))
        if state.collect_fails:
            state.collect_fails -= 1
            raise OSError("(-2147220991, 'An event was unable to invoke any of the subscribers')")
        return "Untitled - Notepad", RAW

    def unpark(x, y):
        state.calls.append(("unpark", x, y))
        if state.unpark_error:
            raise state.unpark_error

    def ocr(img):
        if state.ocr_error:
            raise state.ocr_error
        return [("Hello", (0.1, 0.1, 0.3, 0.2))]

    monkeypatch.setattr(desktop, "focus_window", focus)
    monkeypatch.setattr(desktop, "collect_ui_elements", collect)
    monkeypatch.setattr(computer, "unpark_mouse", unpark)
    monkeypatch.setattr(observers, "ocr_available", lambda: (True, ""))
    monkeypatch.setattr(observers, "ocr_image", ocr)
    monkeypatch.setattr(observers, "focused_control", lambda: "")
    monkeypatch.setattr(observers, "foreground_title", lambda: "Untitled - Notepad")
    monkeypatch.setattr(observers.time, "sleep", lambda s: state.calls.append(("sleep", s)))
    obs = DesktopObserver(ctx=None, window_title="Untitled - Notepad", goal="type hello")

    def snap(hwnd=0):
        obs._rect = (100, 50, 200, 100)
        return Image.new("RGB", (200, 100))

    monkeypatch.setattr(obs, "snapshot", snap)
    monkeypatch.setattr(obs, "_target_hwnd", lambda: 0)
    monkeypatch.setattr(obs, "_window", lambda: 0)
    return obs, state


def test_screen_lists_the_tree_and_the_text_and_unparks_the_mouse_once(screen_fakes):
    obs, state = screen_fakes
    s = obs.screen()
    labels = [i.label for i in s.items]
    assert "Save" in labels and "text" in labels and "Hello" in labels
    assert "view_1055" not in labels  # an unnamed WebView page body covers the whole window: never an option
    assert ("unpark", 200, 100) in state.calls
    obs.screen()
    assert sum(c[0] == "unpark" for c in state.calls) == 1


@pytest.mark.parametrize("error", [desktop.WindowNotInFront("could not bring 'Untitled - Notepad' to the front"),
                                   RuntimeError("focus lock")])
def test_screen_goes_on_with_the_foreground_window_when_focus_is_refused(screen_fakes, error):
    obs, state = screen_fakes
    state.focus_error = error
    state.unpark_error = OSError("no mouse")  # a mouse that can't be moved doesn't stop the screen either
    assert "Save" in [i.label for i in obs.screen().items]


def test_screen_stops_when_the_window_is_missing(screen_fakes):
    obs, state = screen_fakes
    state.focus_error = desktop.WindowNotFound("no window titled 'Untitled - Notepad'")
    with pytest.raises(ToolError, match="no window titled"):
        obs.screen()
    assert not any(c[0] == "collect" for c in state.calls)  # nothing is read, nothing is pressed


def test_screen_retries_the_tree_once_after_a_com_error(screen_fakes):
    obs, state = screen_fakes
    state.collect_fails = 1
    assert "Save" in [i.label for i in obs.screen().items]
    assert [c[0] for c in state.calls if c[0] in ("collect", "sleep")] == ["collect", "sleep", "collect"]


def test_screen_falls_back_to_text_only_when_the_tree_keeps_failing(screen_fakes):
    obs, state = screen_fakes
    state.collect_fails = 2
    s = obs.screen()
    assert s.title == "Untitled - Notepad" and [i.label for i in s.items] == ["Hello"]


def test_screen_without_ocr_keeps_the_tree(screen_fakes):
    obs, state = screen_fakes
    state.ocr_error = RuntimeError("tesseract crashed")
    assert "Hello" not in [i.label for i in obs.screen().items]


# --------------------------------------------- DesktopObserver._target_hwnd and snapshot


class CaptureUser32:
    """user32 with a foreground window, owned dialogs and window rectangles."""

    def __init__(self, fg=10, owners=None, rects=None, visible=None, alive=()):
        self.fg, self.owners, self.rects = fg, owners or {}, rects or {}
        self.visible = visible if visible is not None else set(self.rects)
        self.alive = set(alive)

    def GetForegroundWindow(self):  # noqa: N802 - Win32 names
        return self.fg

    def GetAncestor(self, h, flag):  # noqa: N802
        assert flag == 3  # GA_ROOTOWNER
        return self.owners.get(h, h)

    def IsWindow(self, h):  # noqa: N802
        return h in self.alive

    def IsWindowVisible(self, h):  # noqa: N802
        return h in self.visible

    def EnumWindows(self, cb, lparam):  # noqa: N802
        for h in self.rects:
            cb(h, lparam)
        return True

    def GetWindowRect(self, h, ref):  # noqa: N802
        if h not in self.rects:
            return 0
        r = ref._obj
        r.left, r.top, r.right, r.bottom = self.rects[h]
        return 1


class FakeCapture:
    def __init__(self):
        self.monitors = [{"left": 0, "top": 0, "width": 1920, "height": 1080}]
        self.grabs: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def grab(self, box):
        self.grabs.append(box)
        return SimpleNamespace(size=(box["width"], box["height"]), bgra=b"\x10\x20\x30\x00" * box["width"] * box["height"])


@pytest.fixture
def capture(monkeypatch):
    def install(user32):
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
        monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
        monkeypatch.setattr(computer, "_DPI_SET", True)
        cap = FakeCapture()
        from alice.tools import imaging

        monkeypatch.setattr(imaging, "screen_capture", lambda: cap)
        return cap

    return install


def test_snapshot_captures_the_window_with_the_dialogs_it_opened(capture):
    # 10: Notepad, 11: its Save dialog sticking out to the right, 12: an unrelated window, 13: a tiny owned tooltip
    user32 = CaptureUser32(fg=11, owners={11: 10, 13: 10},
                           rects={10: (100, 100, 500, 400), 11: (300, 200, 700, 500), 12: (0, 0, 1920, 1080),
                                  13: (120, 120, 130, 130)})
    cap = capture(user32)
    obs = DesktopObserver(ctx=None, window_title="Untitled - Notepad")
    img = obs.snapshot()
    assert cap.grabs == [{"left": 100, "top": 100, "width": 600, "height": 400}]
    assert obs._rect == (100, 100, 600, 400) and img.size == (600, 400)
    assert img.getpixel((0, 0)) == (0x30, 0x20, 0x10)  # BGRX -> RGB


def test_snapshot_without_a_usable_window_forgets_the_old_position(capture):
    user32 = CaptureUser32(fg=0)
    cap = capture(user32)
    obs = DesktopObserver(ctx=None, window_title="w")
    obs._rect = (100, 100, 600, 400)  # from the window seen last time
    assert obs.snapshot() is None and obs._rect is None  # used to keep it, so this screen's clicks drifted
    user32.fg = 10
    user32.rects = {10: (100, 100, 120, 120)}  # too small to be a window
    obs._rect = (100, 100, 600, 400)
    assert obs.snapshot() is None and obs._rect is None and cap.grabs == []


def test_snapshot_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert DesktopObserver(ctx=None, window_title="w").snapshot() is None


@pytest.mark.parametrize("fg, owners, expected", [
    (42, {}, 0),             # the target is in front: capture the foreground window
    (43, {43: 42}, 0),       # a dialog the target opened is in front (Save): capture it with its owner
    (99, {}, 42),            # Windows kept another window in front: capture the target itself
])
def test_target_hwnd(monkeypatch, fg, owners, expected):
    user32 = CaptureUser32(fg=fg, owners=owners, alive={42})
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    obs = DesktopObserver(ctx=None, window_title="Untitled - Notepad")
    obs._hwnd = 42
    assert obs._target_hwnd() == expected


def test_target_hwnd_without_a_target(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    obs = DesktopObserver(ctx=None, window_title="Untitled - Notepad")
    monkeypatch.setattr(obs, "_window", lambda: 0)
    assert obs._target_hwnd() == 0
    monkeypatch.setattr(sys, "platform", "linux")
    assert obs._target_hwnd() == 0
