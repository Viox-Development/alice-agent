"""Quick bar paths the other quick tests don't reach (alice/app/quick.py): the screen region picker, a quick bar
whose URL file can't be written or removed, and a running quick bar that answers with something other than 200.

No real screen, Tk window or server: tkinter, PIL.ImageTk and the screen capture are faked."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.app import quick
from alice.config import Config, default_config_dict

# ---------------------------------------------------------------- fake Tk


class FakeCanvas:
    def __init__(self, root, **kw):
        self.root, self.kw, self.items, self.deleted, self.binds, self._next = root, kw, {}, [], {}, 0
        root.canvas = self

    def _add(self, kind, *args, **kw):
        self._next += 1
        self.items[self._next] = (kind, args, kw)
        return self._next

    def create_image(self, *a, **kw):
        return self._add("image", *a, **kw)

    def create_text(self, *a, **kw):
        return self._add("text", *a, **kw)

    def create_rectangle(self, *a, **kw):
        return self._add("rect", *a, **kw)

    def delete(self, item):
        self.deleted.append(item)
        self.items.pop(item, None)

    def bind(self, event, fn):
        self.binds[event] = fn

    def pack(self):
        pass


class FakeTk:
    script: list = []
    last = None

    def __init__(self):
        self.calls, self.binds, self.destroyed, self.canvas = [], {}, False, None
        FakeTk.last = self

    def overrideredirect(self, on):
        self.calls.append(("overrideredirect", on))

    def attributes(self, *a):
        self.calls.append(("attributes", a))

    def geometry(self, g):
        self.calls.append(("geometry", g))

    def bind(self, event, fn):
        self.binds[event] = fn

    def focus_force(self):
        self.calls.append(("focus_force",))

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        for event, x, y in FakeTk.script:
            if self.destroyed:
                break
            target = self.binds if event == "<Escape>" else self.canvas.binds
            target[event](SimpleNamespace(x=x, y=y))


class FakePhoto:
    def __init__(self, img):
        self.img = img


class FakeShot:
    def __init__(self, img):
        self.size = img.size
        r, g, b = img.split()
        self.bgra = Image.merge("RGBA", (b, g, r, Image.new("L", img.size, 255))).tobytes()


class FakeCapture:
    def __init__(self, img, mon):
        self.img, self.monitors, self.grabbed = img, [mon], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def grab(self, mon):
        self.grabbed.append(mon)
        return FakeShot(self.img)


@pytest.fixture
def screen(monkeypatch):
    """A 200x100 screen: left half red, right half blue."""
    img = Image.new("RGB", (200, 100), (255, 0, 0))
    img.paste((0, 0, 255), (100, 0, 200, 100))
    mon = {"left": -200, "top": 0, "width": 200, "height": 100}
    cap = FakeCapture(img, mon)
    tk = types.ModuleType("tkinter")
    tk.Tk, tk.Canvas = FakeTk, FakeCanvas
    imagetk = types.ModuleType("PIL.ImageTk")
    imagetk.PhotoImage = FakePhoto
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setitem(sys.modules, "PIL.ImageTk", imagetk)
    import PIL

    monkeypatch.setattr(PIL, "ImageTk", imagetk, raising=False)
    monkeypatch.setattr("alice.tools.imaging.screen_capture", lambda: cap)
    monkeypatch.setattr(quick.sys, "platform", "linux")
    FakeTk.script = []
    return cap


def test_a_dragged_region_is_cut_from_the_whole_screen(screen):
    FakeTk.script = [("<ButtonPress-1>", 150, 80), ("<B1-Motion>", 120, 50), ("<B1-Motion>", 90, 20),
                     ("<ButtonRelease-1>", 90, 20)]
    img = quick.select_region()
    assert img.size == (60, 60)
    assert img.getpixel((0, 0)) == (255, 0, 0) and img.getpixel((59, 59)) == (0, 0, 255)
    root = FakeTk.last
    assert ("geometry", "200x100+-200+0") in root.calls and ("overrideredirect", True) in root.calls
    assert ("attributes", ("-topmost", True)) in root.calls and root.destroyed
    assert screen.grabbed == [screen.monitors[0]]


def test_the_overlay_is_dimmed_and_titled(screen):
    FakeTk.script = [("<Escape>", 0, 0)]
    quick.select_region()
    canvas = FakeTk.last.canvas
    assert canvas.kw["cursor"] == "crosshair"
    kinds = [kind for kind, *_ in canvas.items.values()]
    assert kinds == ["image", "text"]
    dimmed = canvas.items[1][2]["image"].img
    assert dimmed.getpixel((0, 0))[0] < 255 * 0.6  # darker than the real screen


def test_moving_the_mouse_redraws_the_rectangle_and_the_bright_cut(screen):
    FakeTk.script = [("<ButtonPress-1>", 10, 10), ("<B1-Motion>", 50, 40), ("<B1-Motion>", 60, 70)]
    quick.select_region()
    canvas = FakeTk.last.canvas
    assert canvas.deleted == [4, 3]  # the first rectangle and its bright cut, before drawing the next ones
    rect = [v for v in canvas.items.values() if v[0] == "rect"]
    assert rect == [("rect", (10, 10, 60, 70), {"outline": "#d97757", "width": 2})]
    bright = [v for v in canvas.items.values() if v[0] == "image" and v[1] == (10, 10)]
    assert bright[0][2]["image"].img.size == (50, 60)


def test_a_tiny_drag_draws_no_bright_cut(screen):
    FakeTk.script = [("<ButtonPress-1>", 10, 10), ("<B1-Motion>", 12, 30)]
    quick.select_region()
    kinds = [kind for kind, *_ in FakeTk.last.canvas.items.values()]
    assert kinds == ["image", "text", "rect"]


def test_a_click_without_a_real_drag_selects_nothing(screen):
    FakeTk.script = [("<ButtonPress-1>", 10, 10), ("<ButtonRelease-1>", 15, 40)]
    assert quick.select_region() is None
    assert FakeTk.last.destroyed


def test_escape_cancels(screen):
    FakeTk.script = [("<ButtonPress-1>", 10, 10), ("<Escape>", 0, 0), ("<ButtonRelease-1>", 90, 90)]
    assert quick.select_region() is None


def test_windows_asks_for_real_pixels_first(screen, monkeypatch):
    import ctypes

    calls = []
    monkeypatch.setattr(quick.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(shcore=SimpleNamespace(SetProcessDpiAwareness=calls.append)),
                        raising=False)
    FakeTk.script = [("<Escape>", 0, 0)]
    quick.select_region()
    assert calls == [2]


def test_windows_without_shcore_still_opens(screen, monkeypatch):
    import ctypes

    monkeypatch.setattr(quick.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(), raising=False)  # windll.shcore -> AttributeError
    FakeTk.script = [("<ButtonPress-1>", 0, 0), ("<ButtonRelease-1>", 30, 30)]
    assert quick.select_region().size == (30, 30)


# ---------------------------------------------------------------- the URL file


class FakeServer:
    def __init__(self, state, owns_state=True):
        self.httpd = SimpleNamespace(server_address=("127.0.0.1", 5555))

    def start(self):
        return self

    def stop(self):
        pass


def make_qb(monkeypatch):
    monkeypatch.setattr("alice.app.server.AppServer", FakeServer)
    return quick.QuickBar(Config(default_config_dict()), state=SimpleNamespace(token="TOK"))


def test_an_unwritable_url_file_does_not_stop_the_quick_bar(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(quick, "url_file", lambda: blocker / "quick-url")  # parent is a file
    qb = make_qb(monkeypatch)
    assert qb.url == "http://127.0.0.1:5555/quick?t=TOK"
    qb.stop()  # reading it back fails too: still stops quietly


def test_stop_leaves_another_quick_bars_url_alone(monkeypatch):
    qb = make_qb(monkeypatch)
    quick.url_file().write_text("http://127.0.0.1:6000/quick?t=OTHER", encoding="utf-8")
    qb.stop()
    assert quick.url_file().read_text(encoding="utf-8") == "http://127.0.0.1:6000/quick?t=OTHER"


def test_stop_removes_its_own_url(monkeypatch):
    qb = make_qb(monkeypatch)
    assert quick.url_file().read_text(encoding="utf-8") == qb.url
    qb.stop()
    assert not quick.url_file().exists()


# ---------------------------------------------------------------- open_running


class Answer:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_running_quick_bar_must_answer_200(monkeypatch):
    import urllib.request

    quick.url_file().parent.mkdir(parents=True, exist_ok=True)
    quick.url_file().write_text("http://127.0.0.1:5555/quick?t=TOK\n", encoding="utf-8")
    launched = []
    monkeypatch.setattr(quick.QuickBar, "_launch", staticmethod(launched.append))
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: Answer(204))
    assert quick.open_running() is False and launched == []
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: Answer(200))
    assert quick.open_running() is True and launched == ["http://127.0.0.1:5555/quick?t=TOK"]


def test_the_region_shortcut_pressed_again_opens_no_second_picker(monkeypatch):
    qb = quick.QuickBar.__new__(quick.QuickBar)
    pickers = []

    def picker():
        pickers.append(1)
        if len(pickers) == 1:
            qb.ask_region()  # the key again while the first picker is still on the screen
        return None

    monkeypatch.setattr(quick, "select_region", picker)
    qb.ask_region()
    assert len(pickers) == 1
    qb.ask_region()
    assert len(pickers) == 2, "once it is closed, the key works again"
