"""HUD window: monitor geometry, painting onto the layered window, and one frame of an item (#530).

The Win32 calls are faked (ctypes.windll and the window handles), so no real window ever opens.
"""

from __future__ import annotations

import ctypes
import queue
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.hud import style, window
from alice.hud.model import HudModel, Item

# -- monitor_rect --------------------------------------------------------------------------------------------------

PRIMARY = (1, (0, 0, 1920, 1080))
LEFT = (0, (-1280, 56, 1280, 1024))
RIGHT = (0, (1920, 0, 2560, 1440))


class FakeMonitors:
    """user32 with EnumDisplayMonitors and GetMonitorInfoW for a set of monitors (flags, (x, y, w, h))."""

    def __init__(self, monitors, broken=()):
        self.monitors = dict(enumerate(monitors, start=1))  # handle -> monitor; handles start at 1 (0 reads as NULL)
        self.broken = set(broken)
        self.enum_args = None

    def EnumDisplayMonitors(self, hdc, clip, proc, data):
        self.enum_args = (hdc, clip, data)
        for h in self.monitors:
            if not proc(h, None, None, 0):
                break
        return 1

    def GetMonitorInfoW(self, h, ref):
        if h in self.broken:
            return 0
        mi = ref._obj
        assert mi.cbSize == ctypes.sizeof(mi)
        flags, (x, y, w, hgt) = self.monitors[h]
        mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom = x, y, x + w, y + hgt
        mi.dwFlags = flags
        return 1


@pytest.fixture
def monitors(monkeypatch):
    """Pretend to be on Windows with the given monitors; the callback type is plain Python on every platform."""

    def install(*mons, broken=()):
        user32 = FakeMonitors(mons, broken)
        monkeypatch.setattr(window, "IS_WIN", True)
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
        monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *types: (lambda fn: fn), raising=False)
        return user32

    return install


def test_off_windows_there_is_no_monitor_rect(monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", False)
    assert window.monitor_rect() is None
    assert window.monitor_rect(1) is None


def test_primary_monitor_is_index_zero_even_when_listed_last(monitors):
    user32 = monitors(RIGHT, LEFT, PRIMARY)
    assert window.monitor_rect() == (0, 0, 1920, 1080)
    assert window.monitor_rect(0) == (0, 0, 1920, 1080)
    assert user32.enum_args == (None, None, 0)  # every monitor, on the whole desktop


def test_other_monitors_follow_left_to_right(monitors):
    monitors(RIGHT, PRIMARY, LEFT)
    assert window.monitor_rect(1) == (-1280, 56, 1280, 1024)  # a monitor left of the primary has a negative x
    assert window.monitor_rect(2) == (1920, 0, 2560, 1440)


@pytest.mark.parametrize("index", [3, 99, -1])
def test_a_monitor_index_that_does_not_exist_falls_back_to_the_primary(monitors, index):
    monitors(PRIMARY, RIGHT, LEFT)
    assert window.monitor_rect(index) == (0, 0, 1920, 1080)


def test_single_monitor(monitors):
    monitors(PRIMARY)
    assert window.monitor_rect(1) == (0, 0, 1920, 1080)


def test_monitor_whose_info_cannot_be_read_is_skipped(monitors):
    monitors(PRIMARY, RIGHT, LEFT, broken={3})  # LEFT is handle 3
    assert window.monitor_rect(1) == (1920, 0, 2560, 1440)
    assert window.monitor_rect(2) == (0, 0, 1920, 1080)


def test_no_monitor_found_gives_none(monitors):
    monitors()
    assert window.monitor_rect() is None


def test_hud_window_takes_its_size_from_the_monitor(monitors):
    monitors(PRIMARY, RIGHT)
    w = window.HudWindow(HudModel(), queue.Queue(), monitor=1, win32=FakeWin32(), root=object())
    assert (w.ox, w.oy, w.w, w.h) == (1920, 0, 2560, 1440)


def test_hud_window_without_a_monitor_uses_the_screen_size(monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", False)
    root = SimpleNamespace(winfo_screenwidth=lambda: 1366, winfo_screenheight=lambda: 768)
    w = window.HudWindow(HudModel(), queue.Queue(), win32=FakeWin32(), root=root)
    assert (w.ox, w.oy, w.w, w.h) == (0, 0, 1366, 768)


# -- Win32 and update_layered --------------------------------------------------------------------------------------


class Fn:
    """A Win32 function: records calls, accepts argtypes/restype, returns a set value or the result of a function."""

    def __init__(self, ret=1):
        self.ret = ret
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.ret(*args) if callable(self.ret) else self.ret


class FakeGdi:
    def __init__(self):
        self.buffer = None
        self.bmi = None
        self.CreateCompatibleDC = Fn(0x200)
        self.SelectObject = Fn(0x400)
        self.DeleteObject = Fn()
        self.DeleteDC = Fn()
        self.CreateDIBSection = Fn(self._dib)
        self.fail_dib = False

    def _dib(self, dc, bmi_ref, usage, bits_ref, section, offset):
        if self.fail_dib:
            return 0
        self.bmi = bmi_ref._obj
        size = self.bmi.biWidth * abs(self.bmi.biHeight) * 4
        self.buffer = ctypes.create_string_buffer(size)
        bits_ref._obj.value = ctypes.addressof(self.buffer)
        return 0x300


class FakeUser32:
    def __init__(self):
        self.styles = {}
        self.GetWindowLongPtrW = Fn(lambda hwnd, idx: self.styles.get(hwnd, 0x100))
        self.SetWindowLongPtrW = Fn(lambda hwnd, idx, value: self.styles.__setitem__(hwnd, value) or 0)
        self.GetWindowLongW, self.SetWindowLongW = Fn(0), Fn(0)  # the 32-bit names; 64-bit Python uses the Ptr ones
        self.SetWindowDisplayAffinity = Fn(1)
        self.ShowWindow = Fn(1)
        self.SetWindowPos = Fn(1)
        self.GetDC = Fn(0x100)
        self.ReleaseDC = Fn(1)
        self.UpdateLayeredWindow = Fn(self._ulw)
        self.ulw_ok = 1
        self.painted = None
        self.GetCursorPos = Fn(self._cursor)
        self.cursor = (640, 360)

    def _ulw(self, hwnd, screen, pos, size, mem, src, key, blend, flags):
        self.painted = {"hwnd": hwnd, "screen": screen, "pos": (pos._obj.x, pos._obj.y),
                        "size": (size._obj.cx, size._obj.cy), "mem": mem, "src": (src._obj.x, src._obj.y),
                        "alpha": blend._obj.alpha, "fmt": blend._obj.fmt, "flags": flags}
        return self.ulw_ok

    def _cursor(self, ref):
        if self.cursor is None:
            return 0
        ref._obj.x, ref._obj.y = self.cursor
        return 1


@pytest.fixture
def win32(monkeypatch):
    user32, gdi32 = FakeUser32(), FakeGdi()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, gdi32=gdi32), raising=False)
    return window.Win32(), user32, gdi32


def test_update_layered_paints_premultiplied_pixels_and_moves_the_window(win32):
    w32, user32, gdi32 = win32
    img = Image.new("RGBA", (3, 2), (200, 100, 50, 128))
    img.putpixel((0, 0), (255, 0, 0, 255))

    assert w32.update_layered(77, img, 1920 + 40, 25) is True

    assert (gdi32.bmi.biWidth, gdi32.bmi.biHeight, gdi32.bmi.biBitCount) == (3, -2, 32)  # top-down 32-bit DIB
    raw = gdi32.buffer.raw
    assert raw[0:4] == bytes([0, 0, 255, 255])  # BGRA of opaque red
    b, g, r, a = raw[4:8]
    assert a == 128 and (r, g, b) == pytest.approx((100, 50, 25), abs=1)  # colour multiplied by alpha
    p = user32.painted
    assert p["hwnd"] == 77 and p["pos"] == (1960, 25) and p["size"] == (3, 2) and p["src"] == (0, 0)
    assert p["screen"] == 0x100 and p["mem"] == 0x200
    assert p["alpha"] == 255 and p["fmt"] == 1 and p["flags"] == window.ULW_ALPHA
    # The old bitmap goes back into the DC, then the bitmap, the DC and the screen DC are freed.
    assert gdi32.SelectObject.calls == [(0x200, 0x300), (0x200, 0x400)]
    assert gdi32.DeleteObject.calls == [(0x300,)]
    assert gdi32.DeleteDC.calls == [(0x200,)]
    assert user32.ReleaseDC.calls == [(None, 0x100)]


def test_update_layered_reports_a_failed_paint(win32):
    w32, user32, gdi32 = win32
    user32.ulw_ok = 0
    assert w32.update_layered(77, Image.new("RGBA", (4, 4)), 0, 0) is False
    assert gdi32.DeleteObject.calls and gdi32.DeleteDC.calls and user32.ReleaseDC.calls


def test_update_layered_without_a_bitmap_paints_nothing_but_still_cleans_up(win32):
    w32, user32, gdi32 = win32
    gdi32.fail_dib = True
    assert w32.update_layered(77, Image.new("RGBA", (4, 4)), 0, 0) is False
    assert user32.UpdateLayeredWindow.calls == [] and gdi32.SelectObject.calls == []
    assert gdi32.DeleteDC.calls == [(0x200,)] and user32.ReleaseDC.calls == [(None, 0x100)]


def test_update_layered_converts_an_rgb_image(win32):
    w32, user32, gdi32 = win32
    assert w32.update_layered(5, Image.new("RGB", (2, 2), (10, 20, 30)), 0, 0)
    assert gdi32.buffer.raw[:4] == bytes([30, 20, 10, 255])


def test_win32_window_calls_never_take_focus(win32):
    w32, user32, _gdi32 = win32
    w32.style(9)
    assert user32.styles[9] == 0x100 | window.HUD_EXSTYLE
    assert user32.GetWindowLongW.calls == []  # click-through, layered, never activated
    assert w32.exclude_from_capture(9) is True
    assert user32.SetWindowDisplayAffinity.calls == [(9, window.WDA_EXCLUDEFROMCAPTURE)]
    user32.SetWindowDisplayAffinity.ret = 0  # before Windows 10 2004
    assert w32.exclude_from_capture(9) is False
    w32.show(9, True)
    w32.show(9, False)
    assert user32.ShowWindow.calls == [(9, window.SW_SHOWNOACTIVATE), (9, window.SW_HIDE)]
    (call,) = user32.SetWindowPos.calls  # only showing asks to be on top
    assert call[1] == window.HWND_TOPMOST and call[-1] & window.SWP_NOACTIVATE


def test_win32_falls_back_to_the_32_bit_window_long_calls(monkeypatch):
    user32 = FakeUser32()  # 32-bit Python: user32 has no ...LongPtrW functions
    user32.GetWindowLongW, user32.SetWindowLongW = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
    del user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, gdi32=FakeGdi()), raising=False)
    w32 = window.Win32()
    w32.style(3)
    assert user32.styles[3] & window.WS_EX_TRANSPARENT


def test_cursor_position(win32):
    w32, user32, _gdi32 = win32
    assert w32.cursor_pos() == (640, 360)
    user32.cursor = None
    assert w32.cursor_pos() is None


# -- _paint --------------------------------------------------------------------------------------------------------


class FakeWin32:
    def __init__(self):
        self.calls = []

    def style(self, hwnd):
        self.calls.append(("style", hwnd))

    def exclude_from_capture(self, hwnd):
        self.calls.append(("capture", hwnd))
        return True

    def show(self, hwnd, visible):
        self.calls.append(("show", hwnd, visible))

    def topmost(self, hwnd):
        self.calls.append(("topmost", hwnd))

    def update_layered(self, hwnd, img, x, y):
        self.calls.append(("paint", hwnd, img.size, x, y))
        return True


def _hud(rect=(1920, 0, 1920, 1080), opacity=0.95, win32=None):
    return window.HudWindow(HudModel(), queue.Queue(), win32=win32 if win32 is not None else FakeWin32(),
                            root=object(), rect=rect, opacity=opacity, make_slot=lambda root: (object(), 42))


def _slot(w, kind="box", data=None, shown_at=0.0, hwnd=42):
    data = data or {"x": 300, "y": 200, "w": 120, "h": 40}
    item = Item(kind, data, born=0.0, until=60.0, id="it", seq=7)
    (sprite,) = style.layout([item], w.w, w.h)
    slot = window.Slot(object(), hwnd, style.Anim(shown_at))
    slot.sprite = sprite
    return slot


def _paints(w):
    return [c for c in w.win32.calls if c[0] == "paint"]


def test_an_item_still_animating_returns_true_and_is_shown():
    w = _hud()
    slot = _slot(w)
    assert w._paint(slot, now=0.05) is True  # fading in
    (paint,) = _paints(w)
    sp = slot.sprite
    assert paint[1] == 42 and (paint[3], paint[4]) == (1920 + sp.x, sp.y)  # placed on the HUD's monitor
    assert ("show", 42, True) in w.win32.calls and slot.visible


def test_a_finished_item_returns_false():
    w = _hud()
    slot = _slot(w)
    assert w._paint(slot, now=5.0) is False
    assert len(_paints(w)) == 1 and slot.visible


def test_an_unchanged_frame_is_not_painted_again():
    w = _hud()
    slot = _slot(w)
    w._paint(slot, now=5.0)
    assert w._paint(slot, now=6.0) is False
    assert len(_paints(w)) == 1  # same alpha, size and place: nothing sent to the window
    assert w.win32.calls.count(("show", 42, True)) == 1  # shown once, not again every frame


def test_the_rendered_image_is_cached_while_only_alpha_changes():
    w = _hud()
    slot = _slot(w)
    w._paint(slot, now=0.02)
    base = slot.base
    w._paint(slot, now=0.10)
    assert slot.base is base and len(_paints(w)) == 2  # faded further, same rendered item


def test_a_focus_ring_settles_in_from_larger():
    w = _hud()
    slot = _slot(w)
    w._paint(slot, now=0.01)
    early = slot.last[1]  # the grow factor of the frame just painted
    w._paint(slot, now=5.0)
    assert early > 1.0 and slot.last[1] == 1.0
    assert _paints(w)[0][2] == _paints(w)[1][2]  # the window keeps its size; the ring is drawn smaller inside it


def test_a_critical_edge_light_keeps_breathing():
    w = _hud()
    slot = _slot(w, "edge", {"clock": 3, "severity": "critical"})
    assert w._paint(slot, now=10.0) is True  # the pulse counts as motion while the item is on screen
    slot.anim.gone_at = 10.0
    assert w._paint(slot, now=10.05) is True  # fading out
    assert w._paint(slot, now=11.0) is False  # gone: the light can turn off


def test_a_warning_edge_light_settles():
    w = _hud()
    slot = _slot(w, "edge", {"clock": 9, "severity": "warning"})
    assert w._paint(slot, now=10.0) is False


def test_opacity_scales_the_frame_and_is_clamped():
    assert _hud(opacity=5).opacity == 1.0 and _hud(opacity=0).opacity == 0.2
    w = _hud(opacity=0.5)
    slot = _slot(w)
    w._paint(slot, now=5.0)
    assert slot.last[0] == 0.5


def test_painting_without_a_window_handle_or_win32_only_tracks_state():
    w = _hud()
    slot = _slot(w, hwnd=0)
    assert w._paint(slot, now=0.05) is True
    assert _paints(w) == [] and slot.visible
    w2 = _hud()
    w2.win32 = None
    slot2 = _slot(w2)
    assert w2._paint(slot2, now=5.0) is False and slot2.visible
