"""HUD on Linux X11 (#444): backend choice, the reasons it can't open, and the Xlib/XShape calls.

libX11 and libXext are faked through ctypes.CDLL, so no display is opened and the tests run on every platform.
"""

from __future__ import annotations

import ctypes
import queue
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.hud import backend, supervisor, window, x11
from alice.hud.model import HudModel

DPY = 0x5000


class Fn:
    """A C function: records its calls, returns a value (or what `side` returns); argtypes/restype are kept."""

    def __init__(self, lib, name):
        self.lib, self.name = lib, name
        self.argtypes = self.restype = None

    def __call__(self, *args):
        self.lib.calls.append((self.name, args))
        side = self.lib.side.get(self.name)
        if side is not None:
            return side(*args)
        return self.lib.returns.get(self.name, 1)


class Lib:
    def __init__(self, path, returns=None, side=None):
        self.path, self.calls = path, []
        self.returns, self.side = dict(returns or {}), dict(side or {})
        self._fns: dict[str, Fn] = {}

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        fns = self.__dict__["_fns"]
        if name not in fns:
            fns[name] = Fn(self, name)
        return fns[name]

    def names(self):
        return [c[0] for c in self.calls]

    def args(self, name):
        return [c[1] for c in self.calls if c[0] == name]


def _visual(vis, _screen, depth, cls, ref):
    assert (depth, cls) == (32, x11.TRUE_COLOR)
    ref._obj.visual, ref._obj.depth = 0xBEEF, 32
    return 1


def _pointer(_dpy, _root, r, c, rx, ry, wx, wy, m):
    rx._obj.value, ry._obj.value = 812, 345
    return 1


@pytest.fixture
def xlib(monkeypatch):
    """CDLL returns fake X11/Xext/Xinerama libraries; set .returns / .side on them before X11() to change answers."""
    libs = {
        "X11": Lib("libX11.so.6", returns={"XOpenDisplay": DPY, "XDefaultScreen": 0, "XRootWindow": 0x100,
                                           "XGetSelectionOwner": 0x777, "XCreateWindow": 0x4200001,
                                           "XCreatePixmap": 0x4300001, "XCreateGC": 0x600, "XCreateImage": 0x700,
                                           "XDisplayWidth": 3840, "XDisplayHeight": 1080, "XInternAtom": 99,
                                           "XSetErrorHandler": None},
                   side={"XMatchVisualInfo": _visual, "XQueryPointer": _pointer}),
        "Xext": Lib("libXext.so.6"),
        "Xinerama": Lib("libXinerama.so.1"),
    }
    by_path = {lib.path: lib for lib in libs.values()}
    paths = {name: lib.path for name, lib in libs.items()}
    monkeypatch.setattr(x11.ctypes, "CDLL", lambda path: by_path[path])
    ns = SimpleNamespace(libs=libs, paths=paths, find=lambda name: paths.get(name))
    ns.x, ns.xext, ns.xin = libs["X11"], libs["Xext"], libs["Xinerama"]
    return ns


# -- which backend ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("platform, env, libs, expect", [
    ("win32", {}, set(), None),
    ("linux", {"DISPLAY": ":0"}, {"X11", "Xext"}, None),
    ("linux", {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, {"X11", "Xext"}, None),  # XWayland
    ("darwin", {}, {"objc", "AppKit", "QuartzCore", "CoreGraphics"}, None),  # AppKit (alice/hud/cocoa.py)
    ("darwin", {"DISPLAY": ":0"}, {"X11", "Xext", "objc"}, "AppKit"),
    ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, {"X11", "Xext"}, "Wayland"),
    ("linux", {}, {"X11", "Xext"}, "DISPLAY"),
    ("linux", {"DISPLAY": ":0"}, {"X11"}, "libXext"),
    ("freebsd14", {"DISPLAY": ":0"}, set(), "libX11"),
])
def test_unsupported_reason(platform, env, libs, expect):
    reason = backend.unsupported_reason(platform, env, lambda name: name if name in libs else None)
    if expect is None:
        assert reason is None
    else:
        assert reason and expect in reason


def test_windows_keeps_its_own_win32_backend(monkeypatch):
    monkeypatch.setattr(backend.sys, "platform", "win32")
    assert backend.open_native() is None


def test_an_unsupported_desktop_raises_with_the_reason(monkeypatch):
    monkeypatch.setattr(backend.sys, "platform", "linux")
    monkeypatch.setattr(backend, "unsupported_reason", lambda: "no X11 display (DISPLAY is not set)")
    with pytest.raises(backend.Unsupported, match="DISPLAY"):
        backend.open_native()


def test_linux_gets_x11_windows_a_loop_and_the_monitor(monkeypatch):
    made = []

    class FakeX11:
        def new_window(self):
            made.append(len(made) + 10)
            return made[-1]

        def monitor_rect(self, index):
            return (1920 * index, 0, 1920, 1080)

        def destroy(self, xid):
            made.remove(xid)

        def ask_motion(self):
            pass

    monkeypatch.setattr(backend.sys, "platform", "linux")
    monkeypatch.setattr(backend, "unsupported_reason", lambda: None)
    monkeypatch.setattr(x11, "X11", FakeX11)
    native = backend.open_native(1)
    assert native is not None and isinstance(native.ops, FakeX11) and isinstance(native.root, x11.Loop)
    assert native.rect == (1920, 0, 1920, 1080)
    top, xid = native.make_slot(native.root)
    assert xid == 10 and made == [10]
    top.destroy()
    assert made == []


# -- X11: why it can't open ------------------------------------------------------------------------------------------

def test_a_missing_library_is_unsupported(xlib):
    with pytest.raises(backend.Unsupported, match="libXext"):
        x11.X11(find=lambda name: xlib.paths["X11"] if name == "X11" else None)


def test_a_library_that_fails_to_load_is_unsupported(xlib, monkeypatch):
    def broken(path):
        raise OSError("wrong ELF class")

    monkeypatch.setattr(x11.ctypes, "CDLL", broken)
    with pytest.raises(backend.Unsupported, match="libX11"):
        x11.X11(find=xlib.find)


@pytest.mark.parametrize("lib, fn, value, words", [
    ("X11", "XOpenDisplay", None, "display"),
    ("Xext", "XShapeQueryExtension", 0, "XShape"),
    ("X11", "XMatchVisualInfo", 0, "32-bit"),
    ("X11", "XGetSelectionOwner", 0, "compositing"),
])
def test_each_missing_piece_has_its_reason(xlib, lib, fn, value, words):
    xlib.libs[lib].side.pop(fn, None)
    xlib.libs[lib].returns[fn] = value
    with pytest.raises(backend.Unsupported, match=words):
        x11.X11(find=xlib.find)


def test_the_compositor_is_looked_up_for_the_default_screen(xlib):
    xlib.x.returns["XDefaultScreen"] = 1
    x11.X11(find=xlib.find)
    assert (DPY, b"_NET_WM_CM_S1", 0) in xlib.x.args("XInternAtom")


def test_every_call_gets_pointer_sized_types(xlib):
    x11.X11(find=xlib.find)
    for name in ("XOpenDisplay", "XCreateImage", "XCreateGC", "XSetErrorHandler"):
        assert xlib.x._fns[name].restype is not None  # an int restype would cut a 64-bit pointer
    assert xlib.x._fns["XCreateWindow"].restype is ctypes.c_ulong
    assert xlib.xext._fns["XShapeCombineRectangles"].argtypes[1] is ctypes.c_ulong


# -- X11: the window calls -------------------------------------------------------------------------------------------

@pytest.fixture
def xs(xlib):
    xs = x11.X11(find=xlib.find)
    xlib.x.calls.clear()
    xlib.xext.calls.clear()
    return xs


def test_a_new_window_is_override_redirect_argb_and_a_notification(xs, xlib):
    xid = xs.new_window()
    assert xid == 0x4200001
    (args,) = xlib.x.args("XCreateWindow")
    dpy, parent, x, y, w, h, border, depth, cls, visual, mask, attrs = args
    a = attrs._obj
    assert (dpy, parent, depth, cls, visual) == (DPY, 0x100, 32, x11.INPUT_OUTPUT, 0xBEEF)
    assert (w, h, border) == (1, 1, 0) and x < 0 and y < 0  # hidden off screen until the first paint
    assert mask & x11.CW_OVERRIDE_REDIRECT and a.override_redirect == 1  # the window manager never gives it focus
    assert mask & x11.CW_COLORMAP and a.colormap == xs.colormap  # an ARGB window needs its own colormap
    (prop,) = xlib.x.args("XChangeProperty")
    assert prop[1] == xid and prop[3] == x11.XA_ATOM and prop[4] == 32


def test_style_makes_the_input_region_empty_so_clicks_pass_through(xs, xlib):
    xs.style(0x4200001)
    (args,) = xlib.xext.args("XShapeCombineRectangles")
    assert args == (DPY, 0x4200001, x11.SHAPE_INPUT, 0, 0, None, 0, x11.SHAPE_SET, x11.UNSORTED)


def test_x11_cannot_hide_from_screenshots(xs):
    assert xs.exclude_from_capture(1) is False


def test_show_hide_and_topmost_flush_right_away(xs, xlib):
    xs.show(5, True)
    xs.show(5, False)
    xs.topmost(5)
    assert xlib.x.names() == ["XMapRaised", "XFlush", "XUnmapWindow", "XFlush", "XRaiseWindow", "XFlush"]
    assert xlib.x.args("XRaiseWindow") == [(DPY, 5)]


def test_destroy_closes_the_window(xs, xlib):
    x11.XSlot(xs, 7).destroy()
    assert xlib.x.names() == ["XDestroyWindow", "XFlush"]


def test_cursor_pos_reads_the_pointer_on_the_root_window(xs, xlib):
    assert xs.cursor_pos() == (812, 345)
    assert xlib.x.args("XQueryPointer")[0][:2] == (DPY, 0x100)
    xlib.x.side.pop("XQueryPointer")
    xlib.x.returns["XQueryPointer"] = 0  # the pointer is on another screen
    assert xs.cursor_pos() is None


def test_update_layered_sets_a_premultiplied_argb_background_and_moves_the_window(xs, xlib):
    img = Image.new("RGBA", (3, 2), (200, 100, 50, 128))
    assert xs.update_layered(0x4200001, img, 40, 60) is True
    names = xlib.x.names()
    assert names == ["XCreatePixmap", "XCreateGC", "XCreateImage", "XPutImage", "XMoveResizeWindow",
                     "XSetWindowBackgroundPixmap", "XClearWindow", "XFree", "XFreeGC", "XFreePixmap", "XFlush"]
    assert xlib.x.args("XCreatePixmap") == [(DPY, 0x4200001, 3, 2, 32)]
    (img_args,) = xlib.x.args("XCreateImage")
    data = img_args[5]
    assert img_args[2:5] == (32, x11.ZPIXMAP, 0) and img_args[6:] == (3, 2, 32, 12)
    assert len(data) == 3 * 2 * 4 and data[:4] == bytes([25, 50, 100, 128])  # B, G, R premultiplied, then alpha
    assert xlib.x.args("XMoveResizeWindow") == [(DPY, 0x4200001, 40, 60, 3, 2)]
    assert xlib.x.args("XSetWindowBackgroundPixmap") == [(DPY, 0x4200001, 0x4300001)]
    assert xlib.x.args("XFree") == [(0x700,)]  # the struct only: the pixels are Python's bytes


def test_update_layered_without_a_pixmap_does_nothing(xs, xlib):
    xlib.x.returns["XCreatePixmap"] = 0
    assert xs.update_layered(1, Image.new("RGBA", (2, 2)), 0, 0) is False
    assert xlib.x.names() == ["XCreatePixmap"]


def test_update_layered_frees_what_it_made_when_the_image_fails(xs, xlib):
    xlib.x.returns["XCreateImage"] = None
    assert xs.update_layered(1, Image.new("RGBA", (2, 2)), 0, 0) is False
    names = xlib.x.names()
    assert "XPutImage" not in names and "XFree" not in names
    assert names[-3:] == ["XFreeGC", "XFreePixmap", "XFlush"]


# -- monitors --------------------------------------------------------------------------------------------------------

def _screens(*rects):
    arr = (x11.XineramaScreenInfo * len(rects))()
    for k, (x, y, w, h) in enumerate(rects):
        arr[k] = x11.XineramaScreenInfo(k, x, y, w, h)

    def query(_dpy, n):
        n._obj.value = len(rects)
        return ctypes.cast(arr, ctypes.POINTER(x11.XineramaScreenInfo))

    return query, arr


def test_monitor_rect_comes_from_xinerama(xs, xlib):
    query, keep = _screens((0, 0, 1920, 1080), (1920, 0, 2560, 1440))
    xlib.xin.side["XineramaQueryScreens"] = query
    assert xs.monitor_rect(0) == (0, 0, 1920, 1080)
    assert xs.monitor_rect(1) == (1920, 0, 2560, 1440)
    assert xs.monitor_rect(5) == (0, 0, 1920, 1080)  # a monitor that isn't there: the first one
    assert len(xlib.x.args("XFree")) == 3


@pytest.mark.parametrize("setup", ["no library", "inactive", "no screens"])
def test_without_xinerama_the_whole_screen_is_the_monitor(xlib, setup):
    if setup == "no library":
        xs = x11.X11(find=lambda name: None if name == "Xinerama" else xlib.paths[name])
    else:
        xs = x11.X11(find=xlib.find)
        if setup == "inactive":
            xlib.xin.returns["XineramaIsActive"] = 0
        else:
            xlib.xin.returns["XineramaQueryScreens"] = None
    assert xs.monitor_rect(1) == (0, 0, 3840, 1080)


# -- X errors --------------------------------------------------------------------------------------------------------

def test_x_errors_of_the_hud_are_ignored_and_others_go_to_the_old_handler(xlib):
    seen = []
    old = x11.ErrorHandler(lambda dpy, ev: seen.append(dpy) or 7)
    xlib.x.returns["XSetErrorHandler"] = old
    xs = x11.X11(find=xlib.find)
    (args,) = xlib.x.args("XSetErrorHandler")
    handler = args[0]
    assert handler is xs._handler  # kept alive by the backend
    assert handler(DPY, None) == 0 and seen == []  # a window that is already gone doesn't end the HUD
    assert handler(0x9999, None) == 7 and seen == [0x9999]  # Tk's own display: its handler as before


def test_without_an_old_handler_every_error_is_ignored(xlib):
    xs = x11.X11(find=xlib.find)
    assert xs._handler(0x9999, None) == 0


# -- Loop ------------------------------------------------------------------------------------------------------------

def test_loop_runs_callbacks_in_time_order_and_sleeps_until_they_are_due():
    now = {"t": 100.0}
    slept, ran = [], []

    def sleep(s):
        slept.append(round(s, 3))
        now["t"] += s

    loop = x11.Loop(sleep=sleep, clock=lambda: now["t"])
    loop.after(50, lambda: ran.append("late"))
    loop.after(16, lambda: ran.append("early") or loop.after(0, lambda: ran.append("now")))
    loop.mainloop()
    assert ran == ["early", "now", "late"] and slept == [0.016, 0.034]


def test_destroy_ends_the_loop():
    loop = x11.Loop(sleep=lambda s: None)

    def tick():
        loop.destroy()
        loop.after(16, tick)

    loop.after(0, tick)
    loop.mainloop()
    assert loop.done and len(loop.pending) == 1


def test_the_hud_window_runs_on_x11_without_tk_and_without_a_glass_backdrop(xs, xlib):
    loop = x11.Loop(sleep=lambda s: None)
    slots = []

    def make_slot(root):
        xid = xs.new_window()
        slots.append(xid)
        return x11.XSlot(xs, xid), xid

    w = window.HudWindow(HudModel(), queue.Queue(), win32=xs, root=loop, rect=(0, 0, 1920, 1080),
                         make_slot=make_slot)
    assert w.island.backdrop is None  # a screenshot would see the HUD itself: X11 can't exclude it
    w.inbox.put({"kind": "label", "text": "Fuel ~6 min", "id": "fuel"})
    w.tick()
    assert slots and "XShapeCombineRectangles" in xlib.xext.names()
    assert "XPutImage" in xlib.x.names() and "XMapRaised" in xlib.x.names()
    w.quit()
    loop.after(0, w._loop)
    loop.mainloop()
    assert loop.done


# -- run, supervisor, core -------------------------------------------------------------------------------------------

def test_run_on_an_unsupported_desktop_says_why_and_binds_nothing(monkeypatch, capsys):
    def unsupported(monitor=0):
        raise backend.Unsupported("no X11 display (DISPLAY is not set)")

    monkeypatch.setattr(window, "_dpi_aware", lambda: None)
    monkeypatch.setattr(window.backend, "open_native", unsupported)
    monkeypatch.setattr(window, "bind", lambda port: pytest.fail("no port for a HUD that can't open"))
    assert window.run(41240, {}) == window.EXIT_UNSUPPORTED == supervisor.EXIT_UNSUPPORTED
    assert "DISPLAY" in capsys.readouterr().err


def test_run_hands_the_native_backend_to_the_window(monkeypatch):
    made = {}

    class FakeWindow:
        def __init__(self, model, inbox, **kw):
            made.update(kw)

        def run(self):
            made["ran"] = True

    native = backend.Native(ops="ops", root="loop", rect=(1, 2, 3, 4), make_slot=lambda root: (None, 0))
    monkeypatch.setattr(window, "_dpi_aware", lambda: None)
    monkeypatch.setattr(window.backend, "open_native", lambda monitor=0: native)
    monkeypatch.setattr(window, "bind", lambda port: "sock")
    monkeypatch.setattr(window, "Receiver", lambda sock, inbox: SimpleNamespace(start=lambda: SimpleNamespace(
        stop=lambda: None)))
    monkeypatch.setattr(window, "HudWindow", FakeWindow)
    monkeypatch.setattr(window, "IS_WIN", False)
    assert window.run(41240, {"monitor": 1}) == 0
    assert made["win32"] == "ops" and made["root"] == "loop" and made["rect"] == (1, 2, 3, 4)
    assert made["make_slot"] is native.make_slot and made["monitor"] == 1 and made["ran"]


class Proc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


def test_the_supervisor_stops_restarting_a_hud_that_cannot_open():
    spawned, told = [], []
    sv = supervisor.HudSupervisor(41240, spawn=lambda argv: spawned.append(argv) or Proc(None),
                                  on_unsupported=lambda: told.append(1))
    sv.check(0.0)
    sv.proc.code = supervisor.EXIT_UNSUPPORTED
    for t in (1.0, 2.0, 100.0):
        sv.check(t)
    assert len(spawned) == 1 and told == [1]  # said once, never started again
    assert sv.unsupported and not sv.alive() and sv.restarts == 0


def test_the_supervisor_still_restarts_a_crashed_hud():
    spawned = []
    sv = supervisor.HudSupervisor(41240, spawn=lambda argv: spawned.append(argv) or Proc(None))
    sv.check(0.0)
    sv.proc.code = 1
    sv.check(1.0)
    assert len(spawned) == 2 and sv.restarts == 1 and not sv.unsupported


def test_core_logs_once_and_keeps_desktop_notifications_when_the_hud_cannot_open(monkeypatch):
    from alice.core import cli as core_cli
    from alice.core.notify import Notifier

    events = []
    monkeypatch.setattr(backend, "unsupported_reason", lambda: "this Wayland session has no X11 (XWayland)")
    monkeypatch.setattr(supervisor.HudSupervisor, "start", lambda self: pytest.fail("no HUD to supervise"))
    nt = Notifier(store=None, policy=lambda: None)
    channels = list(nt.channels)
    store = SimpleNamespace(add_event=lambda *a, **k: events.append(a))
    core = SimpleNamespace(notifier=nt, store=store)
    assert core_cli._start_hud(SimpleNamespace(data={"hud": {"enabled": True}}), core) is None
    assert nt.channels == channels
    assert len(events) == 1 and events[0][0] == "error" and "Wayland" in events[0][2] and events[0][3] == "warn"


def test_core_logs_when_the_hud_process_finds_the_desktop_unsupported(monkeypatch):
    from alice.core import cli as core_cli
    from alice.core.notify import Notifier
    from alice.hud import client

    events = []
    monkeypatch.setattr(backend, "unsupported_reason", lambda: None)
    monkeypatch.setattr(supervisor.HudSupervisor, "start", lambda self: self)
    core = SimpleNamespace(notifier=Notifier(store=None, policy=lambda: None),
                           store=SimpleNamespace(add_event=lambda *a, **k: events.append(a)))
    try:
        sv = core_cli._start_hud(SimpleNamespace(data={"hud": {"enabled": True, "port": 41278}}), core)
        sv.proc = Proc(supervisor.EXIT_UNSUPPORTED)
        sv.check(0.0)
        sv.check(5.0)
    finally:
        client.configure(window.PORT, on=False)
    assert len(events) == 1 and "alice hud --demo" in events[0][2]


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="Windows and macOS don't look at DISPLAY")
def test_unsupported_reason_reads_the_real_environment(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert backend.unsupported_reason()
