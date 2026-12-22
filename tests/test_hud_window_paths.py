"""HUD window paths the other HUD tests don't reach: the receiver's error handling, the tkinter and backdrop plumbing,
item windows coming and going in `tick`, the event loop, and the `alice hud` command with its settings.

Nothing here opens a real window, socket on a fixed port, screen capture or hotkey: tkinter, Win32, mss and the
hotkeys are faked.
"""

from __future__ import annotations

import queue
import socket
import sys
import threading
from types import ModuleType, SimpleNamespace

import pytest
from PIL import Image

from alice.hud import style, window
from alice.hud.model import HudModel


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
        self.calls.append(("paint", hwnd, x, y))
        return True


class FakeTop:
    def __init__(self, broken=False):
        self.broken = broken
        self.destroyed = False

    def destroy(self):
        if self.broken:
            raise RuntimeError("the window is already gone")
        self.destroyed = True


class Clock:
    """window.time with a hand-moved monotonic clock (sleep is never needed)."""

    def __init__(self, now=100.0):
        self.now = now

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(window, "time", c)
    return c


def _hud(win32=None, make_slot=None, opacity=0.95, alive=lambda: True, root=None):
    hwnds = iter(range(100, 200))
    return window.HudWindow(HudModel(), queue.Queue(), win32=win32 if win32 is not None else FakeWin32(),
                            root=root if root is not None else object(), rect=(0, 0, 1920, 1080), opacity=opacity,
                            alive=alive, make_slot=make_slot or (lambda root: (FakeTop(), next(hwnds))))


# -- bind and Receiver ---------------------------------------------------------------------------------------------


class FakeSocket:
    def __init__(self, *args, events=(), close_error=False):
        self.args = args
        self.opts = []
        self.bound = None
        self.closed = False
        self.timeout = None
        self.events = list(events)
        self.close_error = close_error
        self.stopper = None

    def setsockopt(self, *opt):
        self.opts.append(opt)

    def bind(self, addr):
        self.bound = addr

    def settimeout(self, t):
        self.timeout = t

    def close(self):
        self.closed = True
        if self.close_error:
            raise OSError("already closed")

    def recvfrom(self, size):
        if not self.events:
            self.stopper()
            raise OSError("closed while stopping")
        ev = self.events.pop(0)
        if isinstance(ev, BaseException):
            raise ev
        return ev, ("127.0.0.1", 5000)


def test_on_windows_the_port_is_taken_exclusively(monkeypatch):
    made = []

    def sock(*args):
        made.append(FakeSocket(*args))
        return made[-1]

    monkeypatch.setattr(window, "IS_WIN", True)
    monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", -5, raising=False)
    monkeypatch.setattr(socket, "socket", sock)
    s = window.bind(41999)
    assert s is made[0] and s.bound == ("127.0.0.1", 41999)
    assert s.opts == [(socket.SOL_SOCKET, -5, 1)]  # a second HUD can't share the port with SO_REUSEADDR tricks


def test_receiver_keeps_listening_through_timeouts_and_transient_errors():
    inbox: queue.Queue = queue.Queue()
    sock = FakeSocket(events=[socket.timeout(), ConnectionResetError(10054, "ICMP port unreachable"),
                              b'{"kind": "clear"}', b"garbage"])
    rx = window.Receiver(sock, inbox)
    assert sock.timeout == 0.5
    waits = []
    rx._stop.wait = lambda t: waits.append(t)  # the pause after an error, without sleeping
    sock.stopper = rx._stop.set
    rx._run()  # returns once the socket fails after stop() was asked for
    assert waits == [0.2]
    assert inbox.get_nowait() == {"kind": "clear"} and inbox.empty()  # garbage is dropped


def test_receiver_stop_tolerates_a_socket_that_is_already_closed():
    sock = FakeSocket(close_error=True)
    rx = window.Receiver(sock, queue.Queue())
    rx.stop()
    assert sock.closed and rx._stop.is_set()


def test_dpi_awareness_comes_from_the_computer_tool(monkeypatch):
    from alice.tools import computer

    called = []
    monkeypatch.setattr(computer, "_dpi_aware", lambda: called.append(True))
    window._dpi_aware()
    assert called == [True]


# -- tkinter plumbing ----------------------------------------------------------------------------------------------


class FakeToplevel:
    def __init__(self, root):
        self.root = root
        self.calls = []

    def withdraw(self):
        self.calls.append("withdraw")

    def overrideredirect(self, flag):
        self.calls.append(("overrideredirect", flag))

    def geometry(self, spec):
        self.calls.append(("geometry", spec))

    def update_idletasks(self):
        self.calls.append("idle")

    def wm_frame(self):
        return "0x1a2b"


class FakeTk:
    def __init__(self):
        self.withdrawn = False

    def withdraw(self):
        self.withdrawn = True

    def winfo_screenwidth(self):
        return 2560

    def winfo_screenheight(self):
        return 1440


@pytest.fixture
def fake_tk(monkeypatch):
    tk = ModuleType("tkinter")
    tk.Toplevel = FakeToplevel
    tk.Tk = FakeTk
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    return tk


@pytest.mark.parametrize("is_win, hwnd", [(True, 0x1A2B), (False, 0)])
def test_a_slot_window_is_hidden_frameless_and_off_screen(fake_tk, monkeypatch, is_win, hwnd):
    monkeypatch.setattr(window, "IS_WIN", is_win)
    top, handle = window._tk_slot("root")
    assert top.root == "root" and handle == hwnd  # outside Windows there is no layered window handle
    assert top.calls == ["withdraw", ("overrideredirect", True), ("geometry", "1x1+-32000+-32000"), "idle"]


def test_without_a_root_the_window_opens_its_own_hidden_tk(fake_tk, monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", False)
    w = window.HudWindow(HudModel(), queue.Queue(), win32=FakeWin32())
    assert isinstance(w.root, FakeTk) and w.root.withdrawn  # only the event loop; never visible itself
    assert (w.w, w.h) == (2560, 1440)


# -- the frosted glass backdrop ------------------------------------------------------------------------------------


class FakeShot:
    def __init__(self, size):
        self.size = size
        self.bgra = bytes([10, 20, 30, 0]) * (size[0] * size[1])


class FakeCapture:
    def __init__(self):
        self.grabs = []
        self.fail = False

    def grab(self, box):
        self.grabs.append(box)
        if self.fail:
            raise OSError("exclusive fullscreen")
        return FakeShot((box["width"], box["height"]))


@pytest.fixture
def capture(monkeypatch):
    from alice.tools import imaging

    cap = FakeCapture()
    opened, me = [], threading.get_ident()  # a thread an earlier test left behind may look at the screen too (#1682)
    monkeypatch.setattr(imaging, "screen_capture", lambda: opened.append(cap) or cap if threading.get_ident() == me else FakeCapture())
    monkeypatch.setattr(style, "blur_backdrop", lambda img, k: ("blurred", img.size, img.getpixel((0, 0))))
    cap.opened = opened
    return cap


def _real_win32_hud():
    """A HudWindow that thinks it is on a real screen (a Win32 instance), without touching ctypes."""
    w32 = window.Win32.__new__(window.Win32)
    w32.calls = []
    w32.style = w32.exclude_from_capture = w32.show = w32.topmost = lambda *a: None
    return window.HudWindow(HudModel(), queue.Queue(), win32=w32, root=object(), rect=(1920, 0, 1920, 1080),
                            make_slot=lambda root: (FakeTop(), 1))


def test_on_a_real_screen_the_island_gets_a_blurred_backdrop(capture, clock):
    w = _real_win32_hud()
    grab = w.island.backdrop
    assert grab is not None
    isl = w.island
    first = grab()
    assert first == ("blurred", (isl.cw, isl.ch), (30, 20, 10))  # BGRX read as RGB
    assert capture.grabs == [{"left": 1920 + isl.x, "top": isl.y, "width": isl.cw, "height": isl.ch}]
    clock.now += window.BACKDROP_EVERY / 2
    assert grab() is first and len(capture.grabs) == 1  # refreshed at most every BACKDROP_EVERY
    clock.now += window.BACKDROP_EVERY
    grab()
    assert len(capture.grabs) == 2 and len(capture.opened) == 1  # one screen capture object, reused


def test_a_backdrop_that_keeps_failing_is_given_up(capture, clock):
    w = _real_win32_hud()
    grab = w.island.backdrop
    capture.fail = True
    for _ in range(5):
        assert grab() is None
        clock.now += 1
    capture.fail = False
    assert grab() is None and len(capture.grabs) == 5  # flat glass from now on: no capture every frame in a game


def test_one_good_capture_resets_the_failure_count(capture, clock):
    grab = _real_win32_hud().island.backdrop
    capture.fail = True
    for _ in range(4):
        grab()
        clock.now += 1
    capture.fail = False
    assert grab() is not None
    capture.fail = True
    for _ in range(4):
        clock.now += 1
        assert grab() is None
    capture.fail = False
    clock.now += 1
    assert grab() is not None  # four failures again, not nine: still trying


def test_a_fake_win32_gets_no_backdrop():
    assert _hud().island.backdrop is None


# -- slots, the Island and the pointer -----------------------------------------------------------------------------


def test_a_slot_whose_window_is_already_gone_is_still_dropped():
    w = _hud(make_slot=lambda root: (FakeTop(broken=True), 7))
    w.slots["x"] = slot = w._new_slot(0.0)
    slot.visible = True
    w._drop("x")
    assert "x" not in w.slots and ("show", 7, False) in w.win32.calls


def test_a_hidden_slot_is_dropped_without_a_hide_call():
    w = _hud()
    w.slots["x"] = w._new_slot(0.0)
    w._drop("x")
    assert not any(c[0] == "show" for c in w.win32.calls)


def test_a_calm_island_is_drawn_at_most_fifteen_times_a_second(clock):
    w = _hud()
    w.model.apply({"kind": "label", "text": "MISSILE", "severity": "critical", "ttl": 60}, clock.now)
    for _ in range(80):  # settle: only the critical pulse keeps beating
        clock.now += 0.02
        w._paint_island(clock.now)
    assert w.island.calm
    paints = len([c for c in w.win32.calls if c[0] == "paint"])
    clock.now += window.CALM_EVERY / 4
    w._paint_island(clock.now)
    assert len([c for c in w.win32.calls if c[0] == "paint"]) == paints  # too soon: skipped
    clock.now += window.CALM_EVERY
    w._paint_island(clock.now)
    assert len([c for c in w.win32.calls if c[0] == "paint"]) == paints + 1


def test_the_island_without_a_handle_or_win32_only_tracks_state(clock):
    w = _hud(make_slot=lambda root: (FakeTop(), 0))
    w.model.apply({"kind": "label", "text": "hi", "ttl": 60}, clock.now)
    w._paint_island(clock.now)
    assert w.slots[window.ISLAND_KEY].visible and w.win32.calls == []


def test_the_island_is_painted_at_full_opacity_untouched(clock, monkeypatch):
    adjusted = []
    monkeypatch.setattr(style, "adjust", lambda img, *a: adjusted.append(a) or img)
    w = _hud(opacity=1.0)
    w.model.apply({"kind": "label", "text": "hi", "ttl": 60}, clock.now)
    w._paint_island(clock.now)
    assert adjusted == [] and any(c[0] == "paint" for c in w.win32.calls)


def test_a_broken_cursor_reading_starts_the_pointer_at_its_target(clock):
    w = _hud()

    def broken():
        raise OSError("no desktop")

    w.win32.cursor_pos = broken
    w.model.apply({"kind": "cursor", "x": 600, "y": 400, "ttl": 5}, clock.now)
    w._paint_pointer(w.model.visible(), clock.now)
    assert w.pointer.start == (600.0, 400.0)  # appears at the target instead of failing the frame
    w.win32.cursor_pos = lambda: None  # the real cursor is unknown
    w.model.apply({"kind": "clear"}, clock.now)
    w.pointer = style.Pointer(1080)
    w.model.apply({"kind": "cursor", "x": 10, "y": 20, "ttl": 5}, clock.now)
    w._paint_pointer(w.model.visible(), clock.now)
    assert w.pointer.start == (10.0, 20.0)


def test_a_pointer_that_was_reset_drops_its_window(clock):
    w = _hud()
    w.model.apply({"kind": "cursor", "x": 600, "y": 400, "ttl": 5}, clock.now)
    w._paint_pointer(w.model.visible(), clock.now)
    assert window.POINTER_KEY in w.slots
    w.pointer.shown_at = None  # no longer active (e.g. finished fading between two frames)
    w._paint_pointer(w.model.visible(), clock.now)
    assert window.POINTER_KEY not in w.slots


def test_the_pointer_without_a_handle_only_tracks_state_and_follows_opacity(clock, monkeypatch):
    adjusted = []
    real = style.adjust
    monkeypatch.setattr(style, "adjust", lambda img, *a: adjusted.append(a) or real(img, *a))
    w = _hud(make_slot=lambda root: (FakeTop(), 0), opacity=0.5)
    w.model.apply({"kind": "cursor", "x": 600, "y": 400, "ttl": 5}, clock.now)
    w._paint_pointer(w.model.visible(), clock.now)
    slot = w.slots[window.POINTER_KEY]
    assert slot.visible and w.win32.calls == [] and adjusted == [(0.5,)]


# -- tick: item windows come and go --------------------------------------------------------------------------------


BOX = {"kind": "box", "x": 300, "y": 200, "w": 120, "h": 40, "ttl": 60, "id": "target"}


def test_an_item_window_fades_out_when_its_item_goes_and_then_closes(clock):
    w = _hud()
    w.inbox.put(BOX)
    w.tick()
    assert "target" in w.slots and w.shown
    hwnd = w.slots["target"].hwnd
    w.inbox.put({"kind": "clear", "id": "target"})
    clock.now += 0.01
    w.tick()
    slot = w.slots["target"]
    assert slot.anim.gone_at == clock.now  # fading out, not closed at once
    clock.now += 5
    w.tick()
    assert "target" not in w.slots and ("show", hwnd, False) in w.win32.calls


def test_an_item_that_comes_back_while_fading_gets_a_fresh_window(clock):
    w = _hud()
    w.inbox.put(BOX)
    w.tick()
    first = w.slots["target"]
    w.inbox.put({"kind": "clear", "id": "target"})
    clock.now += 0.01
    w.tick()
    assert first.anim.gone_at is not None
    w.inbox.put(BOX)
    clock.now += 0.01
    w.tick()
    again = w.slots["target"]
    assert again is not first and again.anim.gone_at is None and first.top.destroyed


def test_visible_windows_ask_to_stay_on_top_every_couple_of_seconds(clock):
    w = _hud()
    w.inbox.put(BOX)
    w.tick()
    tops = [c for c in w.win32.calls if c[0] == "topmost"]
    assert tops  # the first frame with windows already asks
    clock.now += window.TOPMOST_EVERY / 2
    w.tick()
    assert [c for c in w.win32.calls if c[0] == "topmost"] == tops
    clock.now += window.TOPMOST_EVERY
    w.tick()
    assert len([c for c in w.win32.calls if c[0] == "topmost"]) > len(tops)


def test_without_win32_tick_never_asks_for_topmost(clock):
    w = _hud()
    w.win32 = None
    w.inbox.put(BOX)
    w.tick()
    assert w.shown and w.slots["target"].visible


# -- the event loop ------------------------------------------------------------------------------------------------


class FakeRoot:
    def __init__(self):
        self.after_calls = []
        self.destroyed = False
        self.looped = False

    def after(self, ms, fn):
        self.after_calls.append((ms, fn))

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        self.looped = True


def test_run_schedules_the_first_frame_and_enters_the_loop():
    root = FakeRoot()
    w = _hud(root=root)
    w.run()
    assert root.looped and root.after_calls == [(window.TICK_MS, w._loop)]


def test_the_loop_ticks_and_schedules_the_next_frame():
    root = FakeRoot()
    w = _hud(root=root)
    ticks = []
    w.tick = lambda: ticks.append(1)
    w._loop()
    assert ticks == [1] and root.after_calls == [(window.TICK_MS, w._loop)] and not root.destroyed


def test_a_broken_frame_does_not_stop_the_loop():
    root = FakeRoot()
    w = _hud(root=root)

    def boom():
        raise ValueError("one bad item")

    w.tick = boom
    w._loop()
    assert root.after_calls and not root.destroyed


def test_quit_or_a_dead_parent_closes_the_window():
    root = FakeRoot()
    w = _hud(root=root)
    w.quit()
    w._loop()
    assert root.destroyed and root.after_calls == []
    root2 = FakeRoot()
    w2 = _hud(root=root2, alive=lambda: False)
    w2._loop()
    assert root2.destroyed and root2.after_calls == []


# -- the parent watch ----------------------------------------------------------------------------------------------


def test_without_a_parent_the_hud_lives_on():
    assert window._parent_alive(0)() is True


def test_the_parent_is_checked_at_most_every_two_seconds(clock, monkeypatch):
    import psutil

    asked = []
    exists = {"v": True}
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: asked.append(pid) or exists["v"])
    alive = window._parent_alive(4321)
    assert alive() is True and asked == [4321]
    exists["v"] = False
    clock.now += 1
    assert alive() is True and asked == [4321]  # cached
    clock.now += 1.5
    assert alive() is False and asked == [4321, 4321]


# -- alice hud ------------------------------------------------------------------------------------------------------


@pytest.fixture
def hud_config(monkeypatch):
    from alice import config

    data: dict = {}
    monkeypatch.setattr(config, "load_config", lambda *a, **k: SimpleNamespace(data=data))
    return data


@pytest.fixture
def started(monkeypatch):
    calls = {}
    monkeypatch.setattr(window, "run", lambda port, hud, alive=None, **k: calls.update(run=(port, hud, alive)) or 0)
    monkeypatch.setattr(window, "_demo", lambda port, hud: calls.update(demo=(port, hud)) or 0)
    return calls


def test_preview_saves_a_png_without_opening_anything(hud_config, started, tmp_path, capsys):
    out = tmp_path / "hud.png"
    code = window.hud_cmd(["--preview", str(out)])
    with Image.open(out) as img:
        size = img.size
    assert code == 0 and size == (1920, 1080)
    assert str(out) in capsys.readouterr().out and started == {}


def test_demo_and_run_use_the_port_from_the_command_or_the_config(hud_config, started):
    hud_config["hud"] = {"port": 41500}
    window.hud_cmd(["--demo"])
    assert started["demo"] == (41500, {"port": 41500})
    window.hud_cmd(["--port", "41600", "--parent", "0"])
    port, hud, alive = started["run"]
    assert port == 41600 and alive() is True


@pytest.mark.parametrize("hud, port", [
    ({}, window.PORT),
    ({"port": "not a port"}, window.PORT),  # used to crash every start: the supervisor restarted it forever
    ({"port": 0}, window.PORT),
    ("on", window.PORT),  # `hud = "on"` instead of a [hud] table
])
def test_a_missing_or_broken_port_falls_back_to_the_default(hud_config, started, hud, port):
    hud_config["hud"] = hud
    assert window.hud_cmd([]) == 0
    assert started["run"][0] == port


# -- run -----------------------------------------------------------------------------------------------------------


class FakeWindow:
    made: list = []
    fail = False

    def __init__(self, model, inbox, monitor=0, opacity=0.95, alive=None):
        if FakeWindow.fail:
            raise RuntimeError("no display")
        self.model, self.inbox, self.monitor, self.opacity, self.alive = model, inbox, monitor, opacity, alive
        self.ran = False
        FakeWindow.made.append(self)

    def run(self):
        self.ran = True


class FakeReceiver:
    made: list = []

    def __init__(self, sock, inbox):
        self.sock, self.inbox = sock, inbox
        self.stopped = False
        FakeReceiver.made.append(self)

    def start(self):
        return self

    def stop(self):
        self.stopped = True


class FakeHotkeys:
    made: list = []
    fail = False

    def __init__(self, binds):
        self.binds = binds
        self.started = self.stopped = False
        FakeHotkeys.made.append(self)

    def start(self):
        if FakeHotkeys.fail:
            raise OSError("RegisterHotKey failed")
        self.started = True

    def stop(self):
        self.stopped = True


@pytest.fixture
def running(monkeypatch):
    from alice import hotkeys

    for cls in (FakeWindow, FakeReceiver, FakeHotkeys):
        cls.made = []
    FakeWindow.fail = FakeHotkeys.fail = False
    monkeypatch.setattr(window, "_dpi_aware", lambda: None)
    monkeypatch.setattr(window, "bind", lambda port: ("sock", port))
    monkeypatch.setattr(window, "Receiver", FakeReceiver)
    monkeypatch.setattr(window, "HudWindow", FakeWindow)
    monkeypatch.setattr(hotkeys, "WinHotkeys", FakeHotkeys)
    monkeypatch.setattr(window, "IS_WIN", False)
    monkeypatch.setattr(window.backend, "open_native", lambda monitor=0: None)  # the Windows path: Win32 by itself
    return SimpleNamespace(window=FakeWindow, receiver=FakeReceiver, hotkeys=FakeHotkeys)


def test_run_exits_busy_when_another_hud_has_the_port(running, monkeypatch):
    monkeypatch.setattr(window, "bind", lambda port: None)
    assert window.run(41240, {}) == window.EXIT_BUSY
    assert running.receiver.made == [] and running.window.made == []


def test_run_seeds_the_inbox_and_uses_the_settings(running, clock):
    seed = [{"kind": "label", "text": "a"}, {"kind": "clear"}]
    hud = {"mode": "quiet", "monitor": 1, "opacity": 0.5}
    assert window.run(41240, hud, seed=seed) == 0
    (win,) = running.window.made
    (rx,) = running.receiver.made
    assert rx.sock == ("sock", 41240) and rx.stopped and win.ran
    assert [win.inbox.get_nowait(), win.inbox.get_nowait()] == seed
    assert win.model.mode == "quiet" and win.monitor == 1 and win.opacity == 0.5
    assert running.hotkeys.made == []  # global hotkeys exist on Windows only


@pytest.mark.parametrize("hud, monitor, opacity", [
    ({"opacity": 0}, 0, 0.0),  # the faintest HUD (clamped to 0.2 by the window), not the default 0.95
    ({"opacity": "half", "monitor": "second"}, 0, 0.95),  # used to raise ValueError at every restart
    ({"opacity": None, "monitor": [1]}, 0, 0.95),
    ({"monitor": "1"}, 1, 0.95),
])
def test_broken_settings_fall_back_instead_of_crashing(running, hud, monitor, opacity):
    assert window.run(41240, hud) == 0
    (win,) = running.window.made
    assert (win.monitor, win.opacity) == (monitor, opacity)


def test_seconds_end_the_window_and_the_parent_is_still_checked(running, clock):
    parent = {"alive": True}
    window.run(41240, {}, alive=lambda: parent["alive"], seconds=31)
    (win,) = running.window.made
    assert win.alive() is True
    clock.now += 32
    assert win.alive() is False
    clock.now -= 32
    parent["alive"] = False
    assert win.alive() is False


def test_without_seconds_the_window_lives_as_long_as_the_parent(running, clock):
    window.run(41240, {})
    (win,) = running.window.made
    clock.now += 10_000
    assert win.alive() is True


def test_a_window_that_fails_to_open_still_frees_the_port(running):
    running.window.fail = True
    with pytest.raises(RuntimeError):
        window.run(41240, {})
    (rx,) = running.receiver.made
    assert rx.stopped  # the supervisor's next HUD can bind the port again


def test_on_windows_the_hotkeys_are_registered_and_released(running, monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", True)
    window.run(41240, {"hotkey": "<ctrl>+<alt>+h", "mode_hotkey": "<ctrl>+<alt>+h",
                       "history_hotkey": "<ctrl>+<alt>+j"})
    (keys,) = running.hotkeys.made
    (win,) = running.window.made
    assert set(keys.binds) == {"<ctrl>+<alt>+h", "<ctrl>+<alt>+j"}  # a clash keeps the toggle, not both
    keys.binds["<ctrl>+<alt>+h"]()
    keys.binds["<ctrl>+<alt>+j"]()
    assert [win.inbox.get_nowait(), win.inbox.get_nowait()] == [{"kind": "toggle"}, {"kind": "history"}]
    assert keys.started and keys.stopped


def test_on_windows_the_default_hotkeys_cover_mode_and_history(running, monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", True)
    window.run(41240, {})
    (keys,) = running.hotkeys.made
    (win,) = running.window.made
    assert list(keys.binds) == ["<ctrl>+<alt>+h", window.HOTKEYS["mode_hotkey"], window.HOTKEYS["history_hotkey"]]
    keys.binds[window.HOTKEYS["mode_hotkey"]]()
    assert win.inbox.get_nowait() == {"kind": "mode"}


def test_on_windows_an_empty_hotkey_turns_the_hotkeys_off(running, monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", True)
    window.run(41240, {"hotkey": ""})
    assert running.hotkeys.made == []


def test_hotkeys_that_fail_to_register_still_free_the_port(running, monkeypatch):
    monkeypatch.setattr(window, "IS_WIN", True)
    running.hotkeys.fail = True
    with pytest.raises(OSError):
        window.run(41240, {})
    (rx,) = running.receiver.made
    assert rx.stopped and not running.window.made[0].ran


# -- the demo ------------------------------------------------------------------------------------------------------


def test_demo_draws_the_test_items_for_thirty_seconds(monkeypatch):
    got = {}
    monkeypatch.setattr(window, "run", lambda port, hud, **k: got.update(k, port=port) or 0)
    assert window._demo(41240, {}) == 0
    assert got["port"] == 41240 and got["seconds"] == 31
    assert all(m["ttl"] == 30 for m in got["seed"]) and len(got["seed"]) == len(window.demo_items())


def test_demo_goes_to_the_open_hud_when_the_port_is_taken(monkeypatch, capsys):
    from alice.hud import client

    sent, configured = [], []
    monkeypatch.setattr(window, "run", lambda *a, **k: window.EXIT_BUSY)
    monkeypatch.setattr(client, "configure", lambda port, **k: configured.append(port))
    monkeypatch.setattr(client, "send", lambda m: sent.append(m) or True)
    assert window._demo(41300, {}) == 0
    assert configured == [41300] and len(sent) == len(window.demo_items())
    assert "already open" in capsys.readouterr().out


def test_demo_passes_on_another_exit_code(monkeypatch):
    monkeypatch.setattr(window, "run", lambda *a, **k: 7)
    assert window._demo(41240, {}) == 7
