"""HUD window backend for macOS: the same calls as window.Win32, made with AppKit through libobjc and ctypes.

Each HUD item gets its own borderless NSPanel with the non-activating style: it is ordered in with
orderFrontRegardless, so it never becomes the key window and never activates ALICE (a HUD that takes focus in a game
is the one thing it must never do). ignoresMouseEvents makes it click-through, the pointer goes to the window below.
The panel floats at the pop-up menu level, on every Space, next to fullscreen apps too, and is left out of screen
captures (sharingType none). The process runs as an accessory app: no Dock icon, no menu bar.

The image is the contents of a CALayer that the panel's view hosts: a CGImage made from the premultiplied BGRA bytes,
so the window server blends the soft edges and the shadow with what is under it. Changes are made inside a
CATransaction with actions disabled, so Core Animation doesn't fade every frame in.

HUD coordinates are pixels with the origin at the top left, like on Windows. AppKit uses points with the origin at
the bottom left of the main screen; the conversion uses the HUD monitor's backing scale (2 on a Retina display).

No new dependency: libobjc, AppKit, QuartzCore and CoreGraphics ship with every macOS. A missing piece, or a session
with no screen (logged in over SSH), raises Unsupported with the reason.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import platform
from typing import Any, Callable, Iterator

from alice.hud.backend import Unsupported
from alice.hud.x11 import Loop
from alice.i18n import _

CGFloat, NSInteger, NSUInteger = ctypes.c_double, ctypes.c_long, ctypes.c_ulong

STYLE_NONACTIVATING_PANEL = 1 << 7        # NSWindowStyleMaskBorderless (0) | NSWindowStyleMaskNonactivatingPanel
BACKING_BUFFERED = 2                      # NSBackingStoreBuffered
LEVEL_POP_UP_MENU = 101                   # NSPopUpMenuWindowLevel: over normal, floating and status windows
JOIN_ALL_SPACES, STATIONARY, IGNORES_CYCLE, FULLSCREEN_AUXILIARY = 1 << 0, 1 << 4, 1 << 6, 1 << 8
BEHAVIOR = JOIN_ALL_SPACES | STATIONARY | IGNORES_CYCLE | FULLSCREEN_AUXILIARY
ANIMATION_NONE = 2                        # NSWindowAnimationBehaviorNone
SHARING_NONE = 0                          # NSWindowSharingNone: not in screenshots or screen recordings
POLICY_ACCESSORY = 1                      # NSApplicationActivationPolicyAccessory: no Dock icon, no menu bar
EVENT_MASK_ANY = 2**64 - 1                # NSEventMaskAny
DEFAULT_MODE = b"kCFRunLoopDefaultMode"   # the value of NSDefaultRunLoopMode
BITMAP_INFO = 2 | (2 << 12)               # kCGImageAlphaPremultipliedFirst | kCGBitmapByteOrder32Little: BGRA bytes
LIBS = ("objc", "AppKit", "QuartzCore", "CoreGraphics", "CoreFoundation")

# Every selector this backend sends, by the class that answers it ("+" class methods). A test checks the list
# against the real classes on macOS, and against what the backend sends everywhere else.
SELECTORS: dict[str, list[str]] = {
    "NSApplication": ["+sharedApplication", "setActivationPolicy:", "finishLaunching",
                      "nextEventMatchingMask:untilDate:inMode:dequeue:", "sendEvent:"],
    "NSScreen": ["+screens", "frame", "backingScaleFactor"],
    "NSArray": ["count", "objectAtIndex:"],
    "NSEvent": ["+mouseLocation"],
    "NSWorkspace": ["+sharedWorkspace", "accessibilityDisplayShouldReduceMotion"],
    "NSDate": ["+dateWithTimeIntervalSinceNow:"],
    "NSString": ["+stringWithUTF8String:", "retain"],
    "NSColor": ["+clearColor"],
    "NSPanel": ["+alloc", "initWithContentRect:styleMask:backing:defer:", "setReleasedWhenClosed:", "setOpaque:",
                "setBackgroundColor:", "setHasShadow:", "setIgnoresMouseEvents:", "setLevel:",
                "setCollectionBehavior:", "setHidesOnDeactivate:", "setBecomesKeyOnlyIfNeeded:",
                "setAnimationBehavior:", "setSharingType:", "setContentView:", "orderFrontRegardless", "orderOut:",
                "setFrame:display:", "close", "release"],
    "NSView": ["+alloc", "initWithFrame:", "setLayer:", "setWantsLayer:", "release"],
    "CALayer": ["+alloc", "init", "setContents:", "setContentsScale:", "setFrame:", "release"],
    "CATransaction": ["+begin", "+setDisableActions:", "+commit"],
}


class NSPoint(ctypes.Structure):
    _fields_ = [("x", CGFloat), ("y", CGFloat)]


class NSSize(ctypes.Structure):
    _fields_ = [("width", CGFloat), ("height", CGFloat)]


class NSRect(ctypes.Structure):
    _fields_ = [("origin", NSPoint), ("size", NSSize)]


def rect(x: float, y: float, w: float, h: float) -> NSRect:
    return NSRect(NSPoint(x, y), NSSize(w, h))


class ObjC:
    """Messages to Objective-C objects: objc_msgSend called through one ctypes prototype per signature (it must never
    be called as a variadic function: arm64 passes variadic arguments differently). Also the few C calls the
    backend needs: CGImage from bytes, releases and autorelease pools. Replaced with a fake in tests."""

    def __init__(self, find: Callable[[str], str | None] = ctypes.util.find_library, machine: str | None = None):
        paths = {name: find(name) for name in LIBS}
        for name, path in paths.items():
            if not path:
                raise Unsupported(_("{name} is not available", name=name))
        libs = {}
        for name, path in paths.items():
            try:
                libs[name] = ctypes.CDLL(path)
            except OSError as e:
                raise Unsupported(_("{name} could not be loaded", name=name)) from e
        self.lib, self.cg, self.cf = libs["objc"], libs["CoreGraphics"], libs["CoreFoundation"]
        vp, sz = ctypes.c_void_p, ctypes.c_size_t
        sigs: list[tuple[Any, str, list[Any], Any]] = [
            (self.lib, "objc_getClass", [ctypes.c_char_p], vp), (self.lib, "sel_registerName", [ctypes.c_char_p], vp),
            (self.lib, "object_getClass", [vp], vp), (self.lib, "class_respondsToSelector", [vp, vp], ctypes.c_bool),
            (self.lib, "objc_autoreleasePoolPush", [], vp), (self.lib, "objc_autoreleasePoolPop", [vp], None),
            (self.cf, "CFDataCreate", [vp, ctypes.c_char_p, ctypes.c_long], vp), (self.cf, "CFRelease", [vp], None),
            (self.cg, "CGColorSpaceCreateDeviceRGB", [], vp),
            (self.cg, "CGDataProviderCreateWithCFData", [vp], vp), (self.cg, "CGDataProviderRelease", [vp], None),
            (self.cg, "CGImageCreate", [sz, sz, sz, sz, sz, vp, ctypes.c_uint32, vp, vp, ctypes.c_bool,
                                        ctypes.c_int32], vp),
            (self.cg, "CGImageRelease", [vp], None),
        ]
        for lib, name, args, res in sigs:
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, res
        self._send: int = ctypes.cast(self.lib.objc_msgSend, vp).value or 0
        # x86_64 returns structs over 16 bytes (NSRect) through objc_msgSend_stret; arm64 has no such function
        stret = getattr(self.lib, "objc_msgSend_stret", None) if (machine or platform.machine()) == "x86_64" else None
        self._send_stret: int | None = ctypes.cast(stret, vp).value if stret is not None else None
        self._protos: dict[tuple[Any, ...], Any] = {}
        self._sels: dict[str, int] = {}
        self.rgb = self.cg.CGColorSpaceCreateDeviceRGB()

    def cls(self, name: str) -> int | None:
        return self.lib.objc_getClass(name.encode())

    def sel(self, name: str) -> int:
        if name not in self._sels:
            self._sels[name] = self.lib.sel_registerName(name.encode())
        return self._sels[name]

    def msg(self, obj: Any, selector: str, *args: Any, types: tuple[Any, ...] = (), res: Any = ctypes.c_void_p) -> Any:
        address = self._send_stret if res is NSRect and self._send_stret else self._send
        key = (res, types, address)
        fn = self._protos.get(key)
        if fn is None:
            proto = ctypes.CFUNCTYPE(res, ctypes.c_void_p, ctypes.c_void_p, *types)
            fn = self._protos[key] = proto(address)
        return fn(obj, self.sel(selector), *args)

    def responds(self, class_name: str, selector: str) -> bool:
        """Whether the class answers the selector; "+name" asks about a class method."""
        c = self.cls(class_name)
        if not c:
            return False
        if selector.startswith("+"):
            c, selector = self.lib.object_getClass(c), selector[1:]
        return bool(self.lib.class_respondsToSelector(c, self.sel(selector)))

    def image(self, data: bytes, w: int, h: int) -> int | None:
        """A CGImage (owned: release() it) of premultiplied BGRA bytes; the bytes are copied."""
        cf, cg = self.cf, self.cg
        blob = cf.CFDataCreate(None, data, len(data))
        if not blob:
            return None
        provider = cg.CGDataProviderCreateWithCFData(blob)
        cf.CFRelease(blob)
        if not provider:
            return None
        img = cg.CGImageCreate(w, h, 8, 32, w * 4, self.rgb, BITMAP_INFO, provider, None, False, 0)
        cg.CGDataProviderRelease(provider)
        return img

    def release_image(self, img: int) -> None:
        self.cg.CGImageRelease(img)

    @contextlib.contextmanager
    def pool(self) -> Iterator[None]:
        """An autorelease pool: the objects AppKit hands back autoreleased are freed at the end of the block."""
        p = self.lib.objc_autoreleasePoolPush()
        try:
            yield
        finally:
            self.lib.objc_autoreleasePoolPop(p)


class Cocoa:
    """The window calls window.HudWindow makes (style, show, topmost, update_layered...), with AppKit."""

    def __init__(self, monitor: int = 0, objc: Any = None):
        self.objc = o = objc if objc is not None else ObjC()
        self.layers: dict[int, int] = {}  # panel -> the layer its view hosts
        with o.pool():
            self.app = o.msg(o.cls("NSApplication"), "sharedApplication")
            if not self.app:
                raise Unsupported(_("AppKit could not start (no window server?)"))
            o.msg(self.app, "setActivationPolicy:", POLICY_ACCESSORY, types=(NSInteger,), res=ctypes.c_bool)
            o.msg(self.app, "finishLaunching", res=None)
            self.mode = o.msg(o.cls("NSString"), "stringWithUTF8String:", DEFAULT_MODE, types=(ctypes.c_char_p,))
            o.msg(self.mode, "retain")  # kept for the event loop, outside this pool
            self.rect = self._monitor(monitor)

    # -- screen ------------------------------------------------------------------------------------------------------
    def _monitor(self, index: int) -> tuple[int, int, int, int]:
        """Monitor #index (0: the main screen) in pixels, origin at the top left of the main screen."""
        o = self.objc
        screens = o.msg(o.cls("NSScreen"), "screens")
        n = o.msg(screens, "count", res=NSUInteger) if screens else 0
        if not n:
            raise Unsupported(_("macOS reports no screen (a session without a display, such as SSH)"))
        main = o.msg(screens, "objectAtIndex:", 0, types=(NSUInteger,))
        screen = o.msg(screens, "objectAtIndex:", index if 0 <= index < n else 0, types=(NSUInteger,))
        self.main_h = o.msg(main, "frame", res=NSRect).size.height
        f = o.msg(screen, "frame", res=NSRect)
        self.scale = float(o.msg(screen, "backingScaleFactor", res=CGFloat) or 1.0)
        top = self.main_h - f.origin.y - f.size.height
        s = self.scale
        return round(f.origin.x * s), round(top * s), round(f.size.width * s), round(f.size.height * s)

    def monitor_rect(self, index: int = 0) -> tuple[int, int, int, int]:
        return self.rect

    in_points = True  # places from outside: as the Mac's mouse counts

    def monitor_rects(self) -> list[tuple[int, int, int, int]]:
        """Every screen, in the pixels of the one the HUD is on: what is drawn on another one is shown there too."""
        o, s, out = self.objc, self.scale, []
        with o.pool():
            screens = o.msg(o.cls("NSScreen"), "screens")
            for i in range(o.msg(screens, "count", res=NSUInteger) if screens else 0):
                f = o.msg(o.msg(screens, "objectAtIndex:", i, types=(NSUInteger,)), "frame", res=NSRect)
                top = self.main_h - f.origin.y - f.size.height
                out.append((round(f.origin.x * s), round(top * s), round(f.size.width * s), round(f.size.height * s)))
        return out

    def frame(self, x: int, y: int, w: int, h: int) -> NSRect:
        """AppKit frame (points, origin bottom left) of a w x h pixel image whose top left is at pixel (x, y)."""
        s = self.scale
        return rect(x / s, self.main_h - (y + h) / s, w / s, h / s)

    # -- windows -----------------------------------------------------------------------------------------------------
    def new_window(self) -> int:
        """A hidden panel that never takes input, focus or a place in screenshots."""
        o = self.objc
        with o.pool():
            panel = o.msg(o.cls("NSPanel"), "alloc")
            panel = o.msg(panel, "initWithContentRect:styleMask:backing:defer:", rect(-32000, -32000, 1, 1),
                          STYLE_NONACTIVATING_PANEL, BACKING_BUFFERED, False,
                          types=(NSRect, NSUInteger, NSUInteger, ctypes.c_bool))
            for sel, value, kind in (("setReleasedWhenClosed:", False, ctypes.c_bool),
                                     ("setOpaque:", False, ctypes.c_bool),
                                     ("setHasShadow:", False, ctypes.c_bool),  # the image draws its own shadow
                                     ("setIgnoresMouseEvents:", True, ctypes.c_bool),
                                     ("setLevel:", LEVEL_POP_UP_MENU, NSInteger),
                                     ("setCollectionBehavior:", BEHAVIOR, NSUInteger),
                                     ("setHidesOnDeactivate:", False, ctypes.c_bool),  # ALICE is never active
                                     ("setBecomesKeyOnlyIfNeeded:", True, ctypes.c_bool),
                                     ("setAnimationBehavior:", ANIMATION_NONE, NSInteger),
                                     ("setSharingType:", SHARING_NONE, NSUInteger)):
                o.msg(panel, sel, value, types=(kind,), res=None)
            o.msg(panel, "setBackgroundColor:", o.msg(o.cls("NSColor"), "clearColor"), types=(ctypes.c_void_p,),
                  res=None)
            layer = o.msg(o.msg(o.cls("CALayer"), "alloc"), "init")
            view = o.msg(o.msg(o.cls("NSView"), "alloc"), "initWithFrame:", rect(0, 0, 1, 1), types=(NSRect,))
            o.msg(view, "setLayer:", layer, types=(ctypes.c_void_p,), res=None)  # layer-hosting: the layer is ours
            o.msg(view, "setWantsLayer:", True, types=(ctypes.c_bool,), res=None)
            o.msg(panel, "setContentView:", view, types=(ctypes.c_void_p,), res=None)
            o.msg(view, "release", res=None)   # the panel keeps the view, the view keeps the layer
            o.msg(layer, "release", res=None)
        self.layers[panel] = layer
        return panel

    def destroy(self, panel: int) -> None:
        o = self.objc
        if self.layers.pop(panel, None) is None:
            return
        with o.pool():
            o.msg(panel, "orderOut:", None, types=(ctypes.c_void_p,), res=None)
            o.msg(panel, "close", res=None)
            o.msg(panel, "release", res=None)

    # -- the calls window.HudWindow makes ------------------------------------------------------------------------------
    def style(self, panel: int) -> None:
        """Click-through (already set when the panel was made; asked again, it costs nothing)."""
        self.objc.msg(panel, "setIgnoresMouseEvents:", True, types=(ctypes.c_bool,), res=None)

    def exclude_from_capture(self, panel: int) -> bool:
        self.objc.msg(panel, "setSharingType:", SHARING_NONE, types=(NSUInteger,), res=None)
        return True

    def show(self, panel: int, visible: bool) -> None:
        o = self.objc
        with o.pool():
            if visible:
                o.msg(panel, "orderFrontRegardless", res=None)  # in front, without activating ALICE
            else:
                o.msg(panel, "orderOut:", None, types=(ctypes.c_void_p,), res=None)

    def topmost(self, panel: int) -> None:
        with self.objc.pool():
            self.objc.msg(panel, "orderFrontRegardless", res=None)

    def cursor_pos(self) -> tuple[int, int] | None:
        o = self.objc
        p = o.msg(o.cls("NSEvent"), "mouseLocation", res=NSPoint)
        if p is None:
            return None
        s = self.scale
        return round(p.x * s), round((self.main_h - p.y) * s)

    def reduced_motion(self) -> bool:
        """System Settings > Accessibility > Display > Reduce motion."""
        o = self.objc
        with o.pool():
            return bool(o.msg(o.msg(o.cls("NSWorkspace"), "sharedWorkspace"), "accessibilityDisplayShouldReduceMotion",
                              res=ctypes.c_bool))

    def update_layered(self, panel: int, img, x: int, y: int) -> bool:
        """Put the RGBA image on the panel (premultiplied BGRA) and move it so its top left is at pixel (x, y)."""
        o = self.objc
        layer = self.layers.get(panel)
        if layer is None:
            return False
        w, h = img.size
        cg = o.image(img.convert("RGBa").tobytes("raw", "BGRa"), w, h)
        if not cg:
            return False
        ca = o.cls("CATransaction")
        try:
            with o.pool():
                f = self.frame(x, y, w, h)
                o.msg(ca, "begin", res=None)
                o.msg(ca, "setDisableActions:", True, types=(ctypes.c_bool,), res=None)
                o.msg(panel, "setFrame:display:", f, False, types=(NSRect, ctypes.c_bool), res=None)
                o.msg(layer, "setFrame:", rect(0, 0, f.size.width, f.size.height), types=(NSRect,), res=None)
                o.msg(layer, "setContentsScale:", self.scale, types=(CGFloat,), res=None)
                o.msg(layer, "setContents:", cg, types=(ctypes.c_void_p,), res=None)  # the layer retains it
                o.msg(ca, "commit", res=None)
        finally:
            o.release_image(cg)
        return True

    # -- events --------------------------------------------------------------------------------------------------------
    def pump(self, seconds: float) -> None:
        """Wait up to `seconds`, handing AppKit the events that arrive meanwhile (the window server expects it)."""
        o = self.objc
        with o.pool():
            until = o.msg(o.cls("NSDate"), "dateWithTimeIntervalSinceNow:", max(0.0, seconds), types=(ctypes.c_double,))
            while True:
                ev = o.msg(self.app, "nextEventMatchingMask:untilDate:inMode:dequeue:", EVENT_MASK_ANY, until,
                           self.mode, True, types=(NSUInteger, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool))
                if not ev:
                    return
                o.msg(self.app, "sendEvent:", ev, types=(ctypes.c_void_p,), res=None)


class CocoaSlot:
    """What window.HudWindow keeps as a slot's "top": it only ever calls destroy()."""

    def __init__(self, cocoa: Cocoa, panel: int):
        self.cocoa, self.panel = cocoa, panel

    def destroy(self) -> None:
        self.cocoa.destroy(self.panel)


class CocoaLoop(Loop):
    """x11.Loop that spends its waits in AppKit's event queue instead of sleeping, also when a frame runs late."""

    def __init__(self, cocoa: Cocoa, clock: Callable[[], float] | None = None):
        super().__init__(sleep=cocoa.pump, **({"clock": clock} if clock else {}))

    def mainloop(self) -> None:
        while not self.done and self.pending:
            self.pending.sort(key=lambda p: p[0])
            due, fn = self.pending.pop(0)
            self.sleep(max(0.0, due - self.clock()))
            fn()
