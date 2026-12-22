"""HUD on macOS (#444): the AppKit backend, the reasons it can't open, and what it sends to AppKit.

AppKit is faked (FakeObjC stands in for alice.hud.cocoa.ObjC), so no window is opened and the tests run on every
platform. On macOS one more test loads the real libobjc and checks every selector the backend sends exists.
"""

from __future__ import annotations

import contextlib
import ctypes
import queue
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.hud import backend, cocoa, window
from alice.hud.model import HudModel

MAIN = cocoa.rect(0, 0, 1440, 900)  # the main screen in points (a 2880x1800 Retina panel)


class FakeObjC:
    """Records every message; answers like AppKit would for the few that return something."""

    def __init__(self, screens=(MAIN,), scales=(2.0,), events=(), mouse=(100.0, 800.0)):
        self.sent: list[tuple[object, str, tuple]] = []
        self.screens, self.scales = (None if screens is None else list(screens)), list(scales)
        self.events = list(events)
        self.mouse = mouse
        self.ids = 0
        self.images: list[tuple[int, int, int]] = []
        self.released: list[object] = []
        self.pools = 0
        self.open_pools = 0

    def cls(self, name):
        return f"class:{name}"

    def _new(self, kind):
        self.ids += 1
        return f"{kind}#{self.ids}"

    def msg(self, obj, selector, *args, types=(), res=ctypes.c_void_p):
        assert len(args) == len(types), selector  # every argument has its C type
        self.sent.append((obj, selector, args))
        if selector == "alloc":
            return self._new(obj.split(":")[1])
        if selector.startswith("init"):
            return obj
        if selector == "sharedApplication":
            return "app"
        if selector == "screens":
            return "screens" if self.screens is not None else None
        if selector == "count":
            return len(self.screens or [])
        if selector == "objectAtIndex:":
            return f"screen{args[0]}"
        if selector == "frame":
            return self.screens[int(obj.removeprefix("screen"))]
        if selector == "backingScaleFactor":
            return self.scales[int(obj.removeprefix("screen"))]
        if selector == "mouseLocation":
            return None if self.mouse is None else cocoa.NSPoint(*self.mouse)
        if selector == "nextEventMatchingMask:untilDate:inMode:dequeue:":
            return self.events.pop(0) if self.events else None
        if selector in ("clearColor", "stringWithUTF8String:", "dateWithTimeIntervalSinceNow:"):
            return f"{selector}:{args[0] if args else ''}"
        return None

    def image(self, data, w, h):
        assert len(data) == w * h * 4
        self.images.append((w, h, len(data)))
        return f"cgimage#{len(self.images)}"

    def release_image(self, img):
        self.released.append(img)

    @contextlib.contextmanager
    def pool(self):
        self.pools += 1
        self.open_pools += 1
        try:
            yield
        finally:
            self.open_pools -= 1

    def selectors(self, obj=None):
        return [s for o, s, _a in self.sent if obj is None or o == obj]

    def args(self, obj, selector):
        return [a for o, s, a in self.sent if o == obj and s == selector]


@pytest.fixture
def objc():
    return FakeObjC()


@pytest.fixture
def mac(objc):
    return cocoa.Cocoa(0, objc=objc)


# -- which backend ---------------------------------------------------------------------------------------------------

def test_macos_gets_appkit_panels_an_event_loop_and_the_monitor(monkeypatch, objc):
    monkeypatch.setattr(backend.sys, "platform", "darwin")
    monkeypatch.setattr(backend, "unsupported_reason", lambda: None)
    monkeypatch.setattr(cocoa, "ObjC", lambda: objc)
    native = backend.open_native(0)
    assert native is not None and isinstance(native.ops, cocoa.Cocoa) and isinstance(native.root, cocoa.CocoaLoop)
    assert native.rect == (0, 0, 2880, 1800)  # pixels, like on Windows
    top, panel = native.make_slot(native.root)
    assert panel in native.ops.layers
    top.destroy()
    assert panel not in native.ops.layers and "close" in objc.selectors(panel)


def test_a_missing_framework_is_unsupported():
    with pytest.raises(backend.Unsupported, match="AppKit"):
        cocoa.ObjC(find=lambda name: "/usr/lib/libobjc.dylib" if name == "objc" else None)


def test_a_framework_that_fails_to_load_is_unsupported(monkeypatch):
    def cdll(path):
        raise OSError("image not found")

    monkeypatch.setattr(cocoa.ctypes, "CDLL", cdll)
    with pytest.raises(backend.Unsupported, match="objc"):
        cocoa.ObjC(find=lambda name: f"/fake/{name}")


def test_a_session_without_a_screen_is_unsupported():
    with pytest.raises(backend.Unsupported, match="no screen"):
        cocoa.Cocoa(objc=FakeObjC(screens=()))
    with pytest.raises(backend.Unsupported, match="no screen"):
        cocoa.Cocoa(objc=FakeObjC(screens=None))


def test_without_appkit_running_it_is_unsupported(objc, monkeypatch):
    real = objc.msg
    monkeypatch.setattr(objc, "msg", lambda o, s, *a, **k: None if s == "sharedApplication" else real(o, s, *a, **k))
    with pytest.raises(backend.Unsupported, match="AppKit"):
        cocoa.Cocoa(objc=objc)


def test_run_on_macos_without_a_screen_says_why(monkeypatch, capsys):
    monkeypatch.setattr(backend.sys, "platform", "darwin")
    monkeypatch.setattr(backend, "unsupported_reason", lambda: None)
    monkeypatch.setattr(cocoa, "ObjC", lambda: FakeObjC(screens=()))
    monkeypatch.setattr(window, "bind", lambda port: pytest.fail("nothing to bind for"))
    assert window.run(41240, {}) == window.EXIT_UNSUPPORTED
    assert "no screen" in capsys.readouterr().err


# -- the app and its panels ------------------------------------------------------------------------------------------

def test_the_app_is_an_accessory_without_dock_icon_or_menu_bar(mac, objc):
    assert objc.args("app", "setActivationPolicy:") == [(cocoa.POLICY_ACCESSORY,)]
    assert "finishLaunching" in objc.selectors("app")
    assert "activateIgnoringOtherApps:" not in objc.selectors() and "activate" not in objc.selectors()


def test_a_panel_never_takes_focus_or_clicks_and_floats_on_every_space(mac, objc):
    panel = mac.new_window()
    init = objc.args(panel, "initWithContentRect:styleMask:backing:defer:")
    assert init and init[0][1] == cocoa.STYLE_NONACTIVATING_PANEL and init[0][2] == cocoa.BACKING_BUFFERED
    one = {s: a[0] for o, s, a in objc.sent if o == panel and len(a) == 1}
    assert one["setIgnoresMouseEvents:"] is True
    assert one["setOpaque:"] is False and one["setHasShadow:"] is False
    assert one["setHidesOnDeactivate:"] is False  # ALICE is never the active app: panels must not hide
    assert one["setLevel:"] == cocoa.LEVEL_POP_UP_MENU
    assert one["setCollectionBehavior:"] & cocoa.JOIN_ALL_SPACES
    assert one["setCollectionBehavior:"] & cocoa.FULLSCREEN_AUXILIARY
    assert one["setSharingType:"] == cocoa.SHARING_NONE
    assert one["setBackgroundColor:"].startswith("clearColor")
    assert "makeKeyAndOrderFront:" not in objc.selectors() and "makeKeyWindow" not in objc.selectors()


def test_the_view_hosts_a_layer_of_its_own_and_releases_what_the_panel_keeps(mac, objc):
    panel = mac.new_window()
    layer = mac.layers[panel]
    view = objc.args(panel, "setContentView:")[0][0]
    names = objc.selectors(view)
    assert names.index("setLayer:") < names.index("setWantsLayer:")  # layer-hosting, not layer-backed
    assert objc.args(view, "setLayer:") == [(layer,)]
    assert "release" in objc.selectors(view) and "release" in objc.selectors(layer)
    assert objc.open_pools == 0


def test_show_orders_front_without_activating_and_hide_orders_out(mac, objc):
    panel = mac.new_window()
    mac.show(panel, True)
    mac.topmost(panel)
    mac.show(panel, False)
    assert objc.selectors(panel)[-3:] == ["orderFrontRegardless", "orderFrontRegardless", "orderOut:"]


def test_style_keeps_clicks_passing_and_capture_is_excluded(mac, objc):
    panel = mac.new_window()
    mac.style(panel)
    assert mac.exclude_from_capture(panel) is True
    assert objc.args(panel, "setIgnoresMouseEvents:")[-1] == (True,)
    assert objc.args(panel, "setSharingType:")[-1] == (cocoa.SHARING_NONE,)


def test_destroy_closes_once_and_forgets_the_panel(mac, objc):
    panel = mac.new_window()
    mac.destroy(panel)
    mac.destroy(panel)
    assert objc.selectors(panel).count("close") == 1 and objc.selectors(panel).count("release") == 1


# -- pixels and points -----------------------------------------------------------------------------------------------

def test_update_layered_puts_a_bgra_image_on_the_layer_at_the_right_points(mac, objc):
    panel = mac.new_window()
    layer = mac.layers[panel]
    img = Image.new("RGBA", (20, 10), (255, 0, 0, 128))
    assert mac.update_layered(panel, img, 200, 100) is True
    assert objc.images == [(20, 10, 800)]
    f = objc.args(panel, "setFrame:display:")[-1][0]
    # 200x100 px at scale 2 = 100x50 pt from the top left; AppKit counts from the bottom: 900 - 50 - 5 = 845
    assert (f.origin.x, f.origin.y, f.size.width, f.size.height) == (100, 845, 10, 5)
    assert objc.args(layer, "setContents:") == [("cgimage#1",)]
    assert objc.args(layer, "setContentsScale:") == [(2.0,)]
    lf = objc.args(layer, "setFrame:")[-1][0]
    assert (lf.size.width, lf.size.height) == (10, 5)
    assert objc.released == ["cgimage#1"]  # the layer keeps its own reference


def test_update_layered_changes_happen_in_one_transaction_without_animation(mac, objc):
    panel = mac.new_window()
    mac.update_layered(panel, Image.new("RGBA", (4, 4)), 0, 0)
    ca = [s for o, s, _a in objc.sent if o == "class:CATransaction"]
    assert ca == ["begin", "setDisableActions:", "commit"]
    assert objc.args("class:CATransaction", "setDisableActions:") == [(True,)]


def test_the_image_bytes_are_premultiplied_bgra(mac, objc, monkeypatch):
    panel = mac.new_window()
    seen = []
    monkeypatch.setattr(objc, "image", lambda data, w, h: seen.append(data) or "cg")
    mac.update_layered(panel, Image.new("RGBA", (1, 1), (200, 100, 50, 128)), 0, 0)
    b, g, r, a = seen[0]
    assert a == 128 and (r, g, b) == (100, 50, 25)  # every colour channel scaled by alpha, blue first


def test_update_layered_without_an_image_or_panel_does_nothing(mac, objc, monkeypatch):
    panel = mac.new_window()
    assert mac.update_layered("unknown", Image.new("RGBA", (2, 2)), 0, 0) is False
    monkeypatch.setattr(objc, "image", lambda data, w, h: None)
    assert mac.update_layered(panel, Image.new("RGBA", (2, 2)), 0, 0) is False
    assert "setContents:" not in objc.selectors()


def test_the_image_is_released_even_when_appkit_fails(mac, objc, monkeypatch):
    panel = mac.new_window()
    real = objc.msg

    def broken(o, s, *a, **k):
        if s == "setContents:":
            raise OSError("boom")
        return real(o, s, *a, **k)

    monkeypatch.setattr(objc, "msg", broken)
    with pytest.raises(OSError):
        mac.update_layered(panel, Image.new("RGBA", (2, 2)), 0, 0)
    assert objc.released == ["cgimage#1"] and objc.open_pools == 0


def test_a_second_monitor_left_of_and_above_the_main_one():
    second = cocoa.rect(-1920, 900, 1920, 1080)  # 1x, its bottom at the main screen's top
    mac = cocoa.Cocoa(1, objc=FakeObjC(screens=(MAIN, second), scales=(2.0, 1.0)))
    assert mac.monitor_rect(1) == (-1920, -1080, 1920, 1080)
    assert mac.scale == 1.0
    f = mac.frame(-1920, -1080, 100, 40)  # the monitor's top left corner
    assert (f.origin.x, f.origin.y) == (-1920, 900 + 1080 - 40)


def test_an_unknown_monitor_index_falls_back_to_the_main_screen():
    mac = cocoa.Cocoa(5, objc=FakeObjC())
    assert mac.rect == (0, 0, 2880, 1800)


def test_cursor_pos_turns_the_mouse_location_into_top_left_pixels(mac, objc):
    assert mac.cursor_pos() == (200, 200)  # (100, 800) pt from the bottom of a 900 pt screen, at scale 2
    objc.mouse = None
    assert mac.cursor_pos() is None


# -- the event loop --------------------------------------------------------------------------------------------------

def test_pump_hands_every_event_to_appkit_until_the_queue_is_quiet(objc):
    objc.events = ["ev1", "ev2"]
    mac = cocoa.Cocoa(objc=objc)
    mac.pump(0.016)
    assert objc.args("app", "sendEvent:") == [("ev1",), ("ev2",)]
    waits = objc.args("app", "nextEventMatchingMask:untilDate:inMode:dequeue:")
    assert len(waits) == 3 and all(w[0] == cocoa.EVENT_MASK_ANY and w[3] is True for w in waits)
    assert all(w[2] == mac.mode for w in waits)
    assert objc.args("class:NSDate", "dateWithTimeIntervalSinceNow:") == [(0.016,)]


def test_pump_never_waits_a_negative_time(mac, objc):
    mac.pump(-1)
    assert objc.args("class:NSDate", "dateWithTimeIntervalSinceNow:") == [(0.0,)]


def test_the_loop_waits_in_appkit_and_still_pumps_when_a_frame_is_late(mac):
    waits, now = [], [0.0]
    mac.pump = lambda s: waits.append(round(s, 3))
    loop = cocoa.CocoaLoop(mac, clock=lambda: now[0])
    ran = []
    loop.after(16, lambda: ran.append("a"))
    loop.after(0, lambda: ran.append("b"))
    now[0] = 1.0  # both are overdue
    loop.mainloop()
    assert ran == ["b", "a"] and waits == [0.0, 0.0]


def test_the_hud_window_runs_on_appkit(mac, objc):
    loop = cocoa.CocoaLoop(mac, clock=lambda: 0.0)
    mac.pump = lambda s: None
    slots = []

    def make_slot(root):
        panel = mac.new_window()
        slots.append(panel)
        return cocoa.CocoaSlot(mac, panel), panel

    w = window.HudWindow(HudModel(), queue.Queue(), win32=mac, root=loop, rect=mac.rect, make_slot=make_slot)
    assert w.island.backdrop is None
    w.inbox.put({"kind": "label", "text": "Fuel ~6 min", "id": "fuel"})
    w.tick()
    assert slots and objc.images
    assert any(s == "orderFrontRegardless" for s in objc.selectors(slots[0]))
    w.quit()
    loop.after(0, w._loop)
    loop.mainloop()
    assert loop.done


def test_every_selector_sent_is_in_the_checked_list(mac, objc):
    objc.events = ["ev"]
    panel = mac.new_window()
    mac.style(panel)
    mac.exclude_from_capture(panel)
    mac.update_layered(panel, Image.new("RGBA", (2, 2)), 0, 0)
    mac.show(panel, True)
    mac.show(panel, False)
    mac.cursor_pos()
    mac.pump(0)
    mac.destroy(panel)
    listed = {s.removeprefix("+") for sels in cocoa.SELECTORS.values() for s in sels}
    assert set(objc.selectors()) - listed == set()


# -- the real thing --------------------------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "darwin", reason="needs the real libobjc and AppKit")
def test_every_selector_exists_on_the_real_classes():
    o = cocoa.ObjC()
    missing = [f"{c} {s}" for c, sels in cocoa.SELECTORS.items() for s in sels if not o.responds(c, s)]
    assert not missing
    with o.pool():
        assert o.msg(o.cls("NSString"), "stringWithUTF8String:", b"x", types=(ctypes.c_char_p,))
    img = o.image(b"\0\0\0\0" * 4, 2, 2)
    assert img
    o.release_image(img)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_macos_reports_the_frameworks_it_needs():
    assert backend.unsupported_reason() is None


def test_objc_send_picks_stret_only_for_big_structs_on_intel(monkeypatch):
    o = SimpleNamespace(_send=1, _send_stret=2, _protos={}, sel=lambda s: 0)
    calls = []

    class Proto:
        def __init__(self, addr):
            self.addr = addr

        def __call__(self, *a):
            calls.append(self.addr)

    monkeypatch.setattr(cocoa.ctypes, "CFUNCTYPE", lambda *types: Proto)
    cocoa.ObjC.msg(o, "x", "frame", res=cocoa.NSRect)
    cocoa.ObjC.msg(o, "x", "mouseLocation", res=cocoa.NSPoint)
    o._send_stret = None  # arm64
    o._protos = {}
    cocoa.ObjC.msg(o, "x", "frame", res=cocoa.NSRect)
    assert calls == [2, 1, 1]


def test_reduce_motion_is_asked_of_the_workspace(mac, objc):
    assert mac.reduced_motion() is False
    assert objc.selectors()[-2:] == ["sharedWorkspace", "accessibilityDisplayShouldReduceMotion"] and objc.open_pools == 0
