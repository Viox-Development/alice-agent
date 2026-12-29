"""HUD window backend for Linux X11: the same calls as window.Win32, made with Xlib and XShape through ctypes.

Each HUD item gets its own override-redirect window on a 32-bit ARGB visual, so the compositor blends the item's
soft edges and shadow with what is under it (Tk can't: it draws into an ARGB window with the alpha bits left at
zero, and the whole window turns invisible). An empty XShape *input* region makes the window click-through: the
pointer and the keyboard go to the window below. Override-redirect windows are never managed by the window manager,
so they take no focus and get no taskbar entry; they are raised again every couple of seconds like on Windows.

The image is set as the window's background pixmap instead of being drawn on Expose: the X server repaints it by
itself, so the HUD needs no event handling and no Tk (python3-tk is often not installed on Linux).

No new dependency: libX11 and libXext ship with every X11 desktop. A missing piece raises Unsupported with the reason.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import subprocess
import time
from typing import Any, Callable

from alice.hud.backend import Unsupported
from alice.i18n import _

TRUE_COLOR = 4
INPUT_OUTPUT = 1
ZPIXMAP = 2
ALLOC_NONE = 0
CW_BACK_PIXEL, CW_BORDER_PIXEL, CW_OVERRIDE_REDIRECT, CW_COLORMAP = 1 << 1, 1 << 3, 1 << 9, 1 << 13
SHAPE_INPUT, SHAPE_SET, UNSORTED = 2, 0, 0
XA_ATOM, PROP_MODE_REPLACE = 4, 0

ErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


class XVisualInfo(ctypes.Structure):
    _fields_ = [("visual", ctypes.c_void_p), ("visualid", ctypes.c_ulong), ("screen", ctypes.c_int),
                ("depth", ctypes.c_int), ("c_class", ctypes.c_int), ("red_mask", ctypes.c_ulong),
                ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong), ("colormap_size", ctypes.c_int),
                ("bits_per_rgb", ctypes.c_int)]


class XSetWindowAttributes(ctypes.Structure):
    _fields_ = [("background_pixmap", ctypes.c_ulong), ("background_pixel", ctypes.c_ulong),
                ("border_pixmap", ctypes.c_ulong), ("border_pixel", ctypes.c_ulong), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("event_mask", ctypes.c_long),
                ("do_not_propagate_mask", ctypes.c_long), ("override_redirect", ctypes.c_int),
                ("colormap", ctypes.c_ulong), ("cursor", ctypes.c_ulong)]


class XineramaScreenInfo(ctypes.Structure):
    _fields_ = [("screen_number", ctypes.c_int), ("x_org", ctypes.c_short), ("y_org", ctypes.c_short),
                ("width", ctypes.c_short), ("height", ctypes.c_short)]


def _load(name: str, find: Callable[[str], str | None]) -> Any:
    path = find(name)
    if not path:
        raise Unsupported(_("lib{name} is not installed", name=name))
    try:
        return ctypes.CDLL(path)
    except OSError as e:
        raise Unsupported(_("lib{name} could not be loaded", name=name)) from e


def _declare(x11: Any, xext: Any) -> None:
    """Argument and return types: Window, Pixmap and Atom are unsigned long, pointers must not be cut to int."""
    vp, ul, i, u = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint
    sigs = {
        "XOpenDisplay": ([ctypes.c_char_p], vp), "XDefaultScreen": ([vp], i), "XRootWindow": ([vp, i], ul),
        "XDisplayWidth": ([vp, i], i), "XDisplayHeight": ([vp, i], i),
        "XMatchVisualInfo": ([vp, i, i, i, ctypes.POINTER(XVisualInfo)], i),
        "XCreateColormap": ([vp, ul, vp, i], ul), "XInternAtom": ([vp, ctypes.c_char_p, i], ul),
        "XGetSelectionOwner": ([vp, ul], ul),
        "XCreateWindow": ([vp, ul, i, i, u, u, u, i, u, vp, ul, ctypes.POINTER(XSetWindowAttributes)], ul),
        "XChangeProperty": ([vp, ul, ul, ul, i, i, vp, i], i), "XDestroyWindow": ([vp, ul], i),
        "XMapRaised": ([vp, ul], i), "XUnmapWindow": ([vp, ul], i), "XRaiseWindow": ([vp, ul], i),
        "XMoveResizeWindow": ([vp, ul, i, i, u, u], i), "XCreatePixmap": ([vp, ul, u, u, u], ul),
        "XFreePixmap": ([vp, ul], i), "XCreateGC": ([vp, ul, ul, vp], vp), "XFreeGC": ([vp, vp], i),
        "XCreateImage": ([vp, vp, u, i, i, ctypes.c_char_p, u, u, i, i], vp),
        "XPutImage": ([vp, ul, vp, vp, i, i, i, i, u, u], i), "XFree": ([vp], i),
        "XSetWindowBackgroundPixmap": ([vp, ul, ul], i), "XClearWindow": ([vp, ul], i), "XFlush": ([vp], i),
        "XQueryPointer": ([vp, ul, ctypes.POINTER(ul), ctypes.POINTER(ul), ctypes.POINTER(i), ctypes.POINTER(i),
                           ctypes.POINTER(i), ctypes.POINTER(i), ctypes.POINTER(u)], i),
        "XSetErrorHandler": ([ErrorHandler], ErrorHandler),
    }
    for name, (args, res) in sigs.items():
        fn = getattr(x11, name)
        fn.argtypes, fn.restype = args, res
    xext.XShapeQueryExtension.argtypes = [vp, ctypes.POINTER(i), ctypes.POINTER(i)]
    xext.XShapeQueryExtension.restype = i
    xext.XShapeCombineRectangles.argtypes = [vp, ul, i, i, i, vp, i, i, i]
    xext.XShapeCombineRectangles.restype = None


class X11:
    """The window calls window.HudWindow makes (style, show, topmost, update_layered...), on one X connection."""

    def __init__(self, find: Callable[[str], str | None] = ctypes.util.find_library, display: bytes | None = None):
        self.x, self.xext = _load("X11", find), _load("Xext", find)
        self._find = find
        _declare(self.x, self.xext)
        x = self.x
        self.dpy = x.XOpenDisplay(display)
        if not self.dpy:
            raise Unsupported(_("the X11 display could not be opened"))
        self._quiet_errors()
        self.screen = x.XDefaultScreen(self.dpy)
        self.root = x.XRootWindow(self.dpy, self.screen)
        ev, er = ctypes.c_int(), ctypes.c_int()
        if not self.xext.XShapeQueryExtension(self.dpy, ctypes.byref(ev), ctypes.byref(er)):
            raise Unsupported(_("the X server has no XShape extension, so clicks could not pass through"))
        self.vinfo = XVisualInfo()
        if not x.XMatchVisualInfo(self.dpy, self.screen, 32, TRUE_COLOR, ctypes.byref(self.vinfo)):
            raise Unsupported(_("the X server has no 32-bit visual for transparent windows"))
        if not x.XGetSelectionOwner(self.dpy, self._atom(f"_NET_WM_CM_S{self.screen}")):
            raise Unsupported(_("no compositing window manager is running, so the HUD can't be see-through"))
        self.colormap = x.XCreateColormap(self.dpy, self.root, self.vinfo.visual, ALLOC_NONE)
        self._no_motion = False
        self._type = (self._atom("_NET_WM_WINDOW_TYPE"), self._atom("_NET_WM_WINDOW_TYPE_NOTIFICATION"))

    def _atom(self, name: str) -> int:
        return self.x.XInternAtom(self.dpy, name.encode(), 0)

    def _quiet_errors(self) -> None:
        """Xlib's default error handler ends the process: a window that is already gone (BadWindow) must not take
        the HUD down. Errors of other connections still go to the handler that was there before."""
        prev: list[Any] = [None]

        def handler(dpy, event):
            if dpy == self.dpy or not prev[0]:
                return 0
            return prev[0](dpy, event)

        self._handler = ErrorHandler(handler)  # kept: a collected callback would crash on the next error
        prev[0] = self.x.XSetErrorHandler(self._handler)

    # -- screen ------------------------------------------------------------------------------------------------------
    def monitor_rect(self, index: int = 0) -> tuple[int, int, int, int]:
        """(x, y, width, height) of monitor #index from Xinerama; without it, the whole X screen."""
        screens = self.monitor_rects()
        return screens[index] if 0 <= index < len(screens) else screens[0]

    def monitor_rects(self) -> list[tuple[int, int, int, int]]:
        whole = (0, 0, self.x.XDisplayWidth(self.dpy, self.screen), self.x.XDisplayHeight(self.dpy, self.screen))
        path = self._find("Xinerama")
        if not path:
            return [whole]
        try:
            xin = ctypes.CDLL(path)
            xin.XineramaIsActive.argtypes, xin.XineramaIsActive.restype = [ctypes.c_void_p], ctypes.c_int
            xin.XineramaQueryScreens.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
            xin.XineramaQueryScreens.restype = ctypes.POINTER(XineramaScreenInfo)
            if not xin.XineramaIsActive(self.dpy):
                return [whole]
            n = ctypes.c_int()
            info = xin.XineramaQueryScreens(self.dpy, ctypes.byref(n))
            if not info or n.value <= 0:
                return [whole]
            screens = [(info[k].x_org, info[k].y_org, info[k].width, info[k].height) for k in range(n.value)]
            self.x.XFree(info)
        except (OSError, AttributeError):
            return [whole]
        return screens

    def new_window(self) -> int:
        """A hidden 1x1 ARGB window that never takes input or focus."""
        a = XSetWindowAttributes()
        a.override_redirect, a.colormap, a.background_pixel, a.border_pixel = 1, self.colormap, 0, 0
        mask = CW_OVERRIDE_REDIRECT | CW_COLORMAP | CW_BACK_PIXEL | CW_BORDER_PIXEL
        xid = self.x.XCreateWindow(self.dpy, self.root, -32000, -32000, 1, 1, 0, 32, INPUT_OUTPUT, self.vinfo.visual,
                                   mask, ctypes.byref(a))
        kind = ctypes.c_ulong(self._type[1])  # a notification: compositors don't animate or shadow it like a menu
        self.x.XChangeProperty(self.dpy, xid, self._type[0], XA_ATOM, 32, PROP_MODE_REPLACE, ctypes.byref(kind), 1)
        return xid

    def destroy(self, xid: int) -> None:
        self.x.XDestroyWindow(self.dpy, xid)
        self.x.XFlush(self.dpy)

    # -- the calls window.HudWindow makes ------------------------------------------------------------------------------
    def style(self, xid: int) -> None:
        """Click-through: an empty input region, so the pointer goes to the window below."""
        self.xext.XShapeCombineRectangles(self.dpy, xid, SHAPE_INPUT, 0, 0, None, 0, SHAPE_SET, UNSORTED)

    def exclude_from_capture(self, xid: int) -> bool:
        return False  # X11 has no such thing: the Island's glass backdrop stays off (window.HudWindow checks Win32)

    def show(self, xid: int, visible: bool) -> None:
        (self.x.XMapRaised if visible else self.x.XUnmapWindow)(self.dpy, xid)
        self.x.XFlush(self.dpy)

    def topmost(self, xid: int) -> None:
        self.x.XRaiseWindow(self.dpy, xid)
        self.x.XFlush(self.dpy)

    def cursor_pos(self) -> tuple[int, int] | None:
        r, c = ctypes.c_ulong(), ctypes.c_ulong()
        rx, ry, wx, wy, m = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_uint()
        if not self.x.XQueryPointer(self.dpy, self.root, ctypes.byref(r), ctypes.byref(c), ctypes.byref(rx),
                                    ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(m)):
            return None
        return rx.value, ry.value

    def ask_motion(self) -> None:
        """Look the desktop's "Reduce animation" switch up (GNOME and the desktops that share its settings). It starts a
        program, so backend.open_native does it beside the HUD's opening, once."""
        try:
            got = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
                                 capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return  # another desktop: nothing says so
        self._no_motion = got.stdout.strip() == "false"

    def reduced_motion(self) -> bool:
        return self._no_motion

    def update_layered(self, xid: int, img, x: int, y: int) -> bool:
        """Put the RGBA image on the window as its background (premultiplied ARGB32) and move it to (x, y)."""
        xl, d = self.x, self.dpy
        w, h = img.size
        data = img.convert("RGBa").tobytes("raw", "BGRa")  # ARGB32 in the byte order of every common X server
        pix = xl.XCreatePixmap(d, xid, w, h, 32)
        if not pix:
            return False
        gc = xl.XCreateGC(d, pix, 0, None)
        image = xl.XCreateImage(d, self.vinfo.visual, 32, ZPIXMAP, 0, data, w, h, 32, w * 4)
        ok = bool(gc and image)
        if ok:
            xl.XPutImage(d, pix, gc, image, 0, 0, 0, 0, w, h)
            xl.XMoveResizeWindow(d, xid, x, y, w, h)
            xl.XSetWindowBackgroundPixmap(d, xid, pix)  # the server keeps its own reference: freed right below
            xl.XClearWindow(d, xid)
        if image:
            xl.XFree(image)  # only the struct: XDestroyImage would free Python's bytes as well
        if gc:
            xl.XFreeGC(d, gc)
        xl.XFreePixmap(d, pix)
        xl.XFlush(d)
        return ok


class XSlot:
    """What window.HudWindow keeps as a slot's "top": it only ever calls destroy()."""

    def __init__(self, x11: X11, xid: int):
        self.x11, self.xid = x11, xid

    def destroy(self) -> None:
        self.x11.destroy(self.xid)


class Loop:
    """The little of tkinter's root that window.HudWindow uses (after, mainloop, destroy), without Tk."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.sleep, self.clock = sleep, clock
        self.pending: list[tuple[float, Callable[[], None]]] = []
        self.done = False

    def after(self, ms: int, fn: Callable[[], None]) -> None:
        self.pending.append((self.clock() + ms / 1000, fn))

    def mainloop(self) -> None:
        while not self.done and self.pending:
            self.pending.sort(key=lambda p: p[0])
            due, fn = self.pending.pop(0)
            wait = due - self.clock()
            if wait > 0:
                self.sleep(wait)
            fn()

    def destroy(self) -> None:
        self.done = True
