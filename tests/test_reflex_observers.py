"""Reflex screen observers: focused_control, DesktopObserver._window and BrowserObserver.screen.

The Windows-only parts run everywhere: sys.platform is faked, and the UI Automation objects and user32 are fakes,
so nothing reads the real screen, windows or browser."""

from __future__ import annotations

import ctypes
import io
import sys
import types
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.reflex.observers import BrowserObserver, DesktopObserver, focused_control
from alice.tools import browser, desktop

# ------------------------------------------------------------ focused_control


class FakeElementInfo:
    def __init__(self, control_type, name="", parent=None):
        self.control_type, self.name, self.parent = control_type, name, parent


def fake_uia(monkeypatch, focused):
    """Installs fake pywinauto UI Automation modules whose focused element is `focused` (or raises it)."""

    class IUIA:
        def __init__(self):
            self.iuia = SimpleNamespace(GetFocusedElement=self._focused)

        @staticmethod
        def _focused():
            if isinstance(focused, Exception):
                raise focused
            return focused

    pkg = types.ModuleType("pywinauto")
    defines = types.ModuleType("pywinauto.uia_defines")
    defines.IUIA = IUIA
    info = types.ModuleType("pywinauto.uia_element_info")
    info.UIAElementInfo = lambda el: el  # the fake "COM element" already is the element info
    monkeypatch.setitem(sys.modules, "pywinauto", pkg)
    monkeypatch.setitem(sys.modules, "pywinauto.uia_defines", defines)
    monkeypatch.setitem(sys.modules, "pywinauto.uia_element_info", info)
    monkeypatch.setattr(sys, "platform", "win32")


def test_focused_control_is_empty_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert focused_control() == ""


def test_focused_control_inside_a_dialog_reports_the_dialog(monkeypatch):
    main = FakeElementInfo("Window", "Untitled - Notepad", FakeElementInfo("Pane", "Desktop"))
    dialog = FakeElementInfo("Window", "Save As", main)
    pane = FakeElementInfo("Pane", "", FakeElementInfo("Pane", "", dialog))
    fake_uia(monkeypatch, FakeElementInfo("Edit", "File name:", pane))
    assert focused_control() == "Edit 'File name:' in window 'Save As'"  # the nearest window, not the main one


def test_focused_control_without_a_window_ancestor(monkeypatch):
    fake_uia(monkeypatch, FakeElementInfo("Button", "Start", FakeElementInfo("Pane", "Taskbar", None)))
    assert focused_control() == "Button 'Start'"


def test_focused_control_stops_at_an_element_without_a_type(monkeypatch):
    top = FakeElementInfo("", "", FakeElementInfo("Window", "never reached"))
    fake_uia(monkeypatch, FakeElementInfo("Edit", None, top))
    assert focused_control() == "Edit ''"


def test_focused_control_cuts_long_names(monkeypatch):
    window = FakeElementInfo("Window", "W" * 100)
    fake_uia(monkeypatch, FakeElementInfo("Document", "D" * 100, window))
    assert focused_control() == f"Document '{'D' * 60}' in window '{'W' * 60}'"


def test_focused_control_gives_up_after_twenty_parents(monkeypatch):
    p = FakeElementInfo("Window", "too far")
    for _ in range(25):
        p = FakeElementInfo("Pane", "", p)
    fake_uia(monkeypatch, FakeElementInfo("Edit", "x", p))
    assert focused_control() == "Edit 'x'"


def test_focused_control_that_cant_be_read_is_empty(monkeypatch):
    fake_uia(monkeypatch, OSError("COM error 0x80040201"))
    assert focused_control() == ""


# ------------------------------------------------------- DesktopObserver._window


class FakeUser32:
    def __init__(self, alive=()):
        self.alive = set(alive)
        self.checked: list[int] = []

    def IsWindow(self, hwnd):  # noqa: N802 - the Win32 name
        self.checked.append(hwnd)
        return hwnd in self.alive


@pytest.fixture
def win(monkeypatch):
    """Windows with a fake user32 and a fake title search that counts its calls."""
    monkeypatch.setattr(sys, "platform", "win32")
    user32 = FakeUser32()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    found = SimpleNamespace(handle=4242, searches=[], fail=False)

    def foreground_uia(title):
        found.searches.append(title)
        if found.fail:
            raise LookupError(f"no window '{title}'")
        return SimpleNamespace(handle=found.handle)

    monkeypatch.setattr(desktop, "_foreground_uia", foreground_uia)
    return SimpleNamespace(user32=user32, found=found)


def observer(title):
    return DesktopObserver(ctx=None, window_title=title)


def test_window_is_found_by_title_and_cached(win):
    obs = observer("Untitled - Notepad")
    assert obs._window() == 4242 and win.found.searches == ["Untitled - Notepad"]
    win.user32.alive.add(4242)
    assert obs._window() == 4242
    assert win.found.searches == ["Untitled - Notepad"]  # a cache hit doesn't scan the windows again
    assert win.user32.checked == [4242]


def test_closed_window_is_searched_again(win):
    obs = observer("Untitled - Notepad")
    obs._window()
    win.found.handle = 5151  # the window was closed and opened again
    assert obs._window() == 5151 and len(win.found.searches) == 2


def test_missing_window_returns_nothing(win):
    win.found.fail = True
    obs = observer("Setup - Sonora")
    assert obs._window() == 0 and obs._hwnd == 0


def test_window_without_a_handle_returns_nothing(win):
    win.found.handle = None
    assert observer("Untitled - Notepad")._window() == 0


def test_no_title_means_no_window_search(win):
    assert observer(None)._window() == 0 and win.found.searches == []


def test_no_window_search_off_windows(win, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert observer("Untitled - Notepad")._window() == 0 and win.found.searches == []


# ------------------------------------------------------- BrowserObserver.screen


def jpeg(size=(64, 48), color=(10, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def dom_item(id_, tag="a", role="", text="", type_="", placeholder="", href="", value="", in_view=True):
    return {"id": id_, "tag": tag, "role": role, "text": text, "type": type_, "placeholder": placeholder,
            "href": href, "value": value, "inView": in_view}


class FakePage:
    def __init__(self, shot=None):
        self.url = "https://example.test/login"
        self.shot = shot if shot is not None else jpeg()
        self.screenshots: list[dict] = []
        self.load_fails = False

    def wait_for_load_state(self, state, timeout):
        if self.load_fails:
            raise TimeoutError("still loading")

    def title(self):
        return "Sign in"

    def screenshot(self, **kw):
        self.screenshots.append(kw)
        if isinstance(self.shot, Exception):
            raise self.shot
        return self.shot


class FakeBrowser:
    attached = False

    def __init__(self, items, page):
        self.items, self.page = items, page

    def snapshot(self, limit):
        return self.items


ITEMS = [
    dom_item(1, tag="input", type_="email", placeholder="Email"),
    dom_item(2, tag="input", type_="password", placeholder="Password", value="secret-0000"),
    dom_item(3, tag="button", role="button", text="Sign in"),
    dom_item(4, tag="input", type_="checkbox", text="Remember me"),
    dom_item(5, tag="a", href="/forgot", in_view=False),
]


def browser_observer(monkeypatch, items=ITEMS, page=None):
    page = page or FakePage()
    monkeypatch.setattr(browser, "get_browser", lambda ctx: FakeBrowser(items, page))
    return BrowserObserver(ctx=None), page


def test_screen_returns_the_page_elements_and_its_image_together(monkeypatch):
    obs, page = browser_observer(monkeypatch)
    s = obs.screen("sign in with my email")

    assert (s.title, s.location) == ("Sign in", "https://example.test/login")
    assert page.screenshots == [{"type": "jpeg", "quality": 80}]
    assert isinstance(s.image, Image.Image) and s.image.size == (64, 48)
    by_ref = {i.ref: i for i in s.items}
    assert set(by_ref) == {1, 2, 3, 4, 5}
    assert all(i.source == "dom" and i.rect is None for i in s.items)  # DOM positions are unknown
    assert (by_ref[1].role, by_ref[1].label, by_ref[1].editable) == ("input[email]", "Email", True)
    assert (by_ref[2].value, by_ref[2].editable) == ("secret-0000", True)
    assert (by_ref[3].role, by_ref[3].label, by_ref[3].editable) == ("button", "Sign in", False)
    assert by_ref[4].editable is False  # a checkbox is an input you can't type into
    assert (by_ref[5].label, by_ref[5].context) == ("/forgot", "below, needs scrolling")
    assert by_ref[1].context == ""


def test_screen_without_an_image_still_lists_the_elements(monkeypatch):
    obs, _ = browser_observer(monkeypatch, page=FakePage(shot=RuntimeError("page crashed")))
    s = obs.screen()
    assert s.image is None and len(s.items) == len(ITEMS)


def test_screen_of_a_page_that_is_still_loading(monkeypatch):
    page = FakePage()
    page.load_fails = True
    obs, _ = browser_observer(monkeypatch, page=page)
    s = obs.screen()
    assert s.title == "Sign in" and s.image is not None


def test_screen_of_an_empty_page(monkeypatch):
    obs, _ = browser_observer(monkeypatch, items=[])
    s = obs.screen()
    assert s.items == [] and s.image is not None


def test_screen_skips_elements_with_nothing_to_show(monkeypatch):
    obs, _ = browser_observer(monkeypatch, items=[dom_item(1, tag="div"), dom_item(2, tag="textarea")])
    [item] = obs.screen().items
    assert item.ref == 2 and item.editable and item.label == ""  # an empty text box stays: it can be typed into

