"""Which window backend draws the HUD on this computer, and why there is none.

Windows keeps its layered windows (window.Win32). Linux uses X11 (alice/hud/x11.py), macOS uses AppKit
(alice/hud/cocoa.py). Anything else, a Wayland session without XWayland or a missing library, gets no HUD: the core logs the reason once and goes on, notifications
then arrive as the desktop's own.
"""

from __future__ import annotations

import ctypes.util
import os
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from alice.i18n import _


class Unsupported(Exception):
    """The HUD can't open here; the message says why, in the interface language."""


@dataclass
class Native:
    """What window.HudWindow needs from a non-Windows backend."""

    ops: Any                                    # the calls window.Win32 makes: style, show, topmost, update_layered...
    root: Any                                   # the event loop: after, mainloop, destroy
    rect: tuple[int, int, int, int]             # the monitor, (x, y, width, height)
    make_slot: Callable[[Any], tuple[Any, int]]  # a new hidden window: (object with destroy(), handle)


def unsupported_reason(platform: str | None = None, env: Mapping[str, str] | None = None,
                       find: Callable[[str], str | None] = ctypes.util.find_library) -> str | None:
    """Why the HUD can't open here, without opening anything; None when it may. The HUD process makes the full check
    (display, XShape, compositor; a screen on macOS) and exits with window.EXIT_UNSUPPORTED if that fails."""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    if platform == "win32":
        return None
    if platform == "darwin":
        for lib in ("objc", "AppKit", "QuartzCore", "CoreGraphics"):
            if not find(lib):
                return _("{name} is not available", name=lib)
        return None
    if not env.get("DISPLAY"):
        if env.get("WAYLAND_DISPLAY"):
            return _("this Wayland session has no X11 (XWayland), and the HUD needs it")
        return _("no X11 display (DISPLAY is not set)")
    for lib in ("X11", "Xext"):
        if not find(lib):
            return _("lib{name} is not installed", name=lib)
    return None


def open_native(monitor: int = 0) -> Native | None:
    """The backend for this platform; None on Windows (window.HudWindow builds Win32 itself). Raises Unsupported."""
    if sys.platform == "win32":
        return None
    reason = unsupported_reason()
    if reason:
        raise Unsupported(reason)
    if sys.platform == "darwin":
        from alice.hud.cocoa import Cocoa, CocoaLoop, CocoaSlot

        cocoa = Cocoa(monitor)

        def make_panel(_root: Any) -> tuple[Any, int]:
            panel = cocoa.new_window()
            return CocoaSlot(cocoa, panel), panel

        return Native(ops=cocoa, root=CocoaLoop(cocoa), rect=cocoa.monitor_rect(monitor), make_slot=make_panel)
    from alice.hud.x11 import X11, Loop, XSlot

    x11 = X11()
    threading.Thread(target=x11.ask_motion, daemon=True, name="alice-hud-motion").start()

    def make_slot(_root: Any) -> tuple[Any, int]:
        xid = x11.new_window()
        return XSlot(x11, xid), xid

    return Native(ops=x11, root=Loop(), rect=x11.monitor_rect(monitor), make_slot=make_slot)
