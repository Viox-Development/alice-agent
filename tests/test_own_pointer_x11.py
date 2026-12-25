"""ALICE's own mouse and keyboard on Linux X11 (#1827). First over a fake of the X calls, on any OS; then, where there is an Xvfb,
with a server of the test's own and a window in it. The user's screen is never touched."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS
from typing import Any

import pytest

from alice.modes import drive, own, policy
from alice.modes.own import LetGo, NotOwn, x11, x11_api
from alice.modes.own.pointer import OwnPointer
from alice.modes.own.x11 import XHand
from alice.modes.own.x11_api import Place
from alice.tools import computer
from alice.tools.base import ToolError

USER, APP, DIALOG, MENU, OTHER = 0x100001, 0x200001, 0x200002, 0x200009, 0x300001
KEYS = {0xFFE1: 50, 0xFFE3: 37, 0xFFE9: 64, 0xFF0D: 36, 0xFF1B: 9, 0xFFC1: 70, 0xFF09: 23, 0xFFC7: 76}


class FakeX:
    """The user is in USER at the left, x below 1000; the app ALICE works in is at 1000, its title bar above y 10; OTHER is at 2000."""

    def __init__(self) -> None:
        self.front, self.at, self.log, self.pair = USER, (1500, 500), [], False
        self.menu_catches = self.presses_now = self.takes = False
        self.catching = 0  # Escapes until the menu is closed
        self.mute = self.closed = False
        self.covered = 0
        self.dialogs: dict[int, int] = {}
        self.fails = ""
        self.user_at = (500, 500)

    def note(self, *what: Any) -> None: self.log.append(what)
    def did(self, *kinds: str) -> list[tuple[Any, ...]]: return [e for e in self.log if e[0] in kinds]

    def ensure(self) -> bool:
        if self.fails:
            raise OSError(self.fails)
        new, self.pair = not self.pair, True
        return new

    def drop(self) -> bool:
        if self.mute:
            return False
        if self.pair:
            self.note("gone")
        self.pair = False
        return True

    def active(self) -> int: return self.front
    def managed(self, w: int) -> bool: return w != MENU
    def app(self, w: int) -> int: return w & ~0xFFFFF
    def alive(self, w: int) -> bool: return bool(w) and not (self.closed and w == APP)
    def title(self, w: int) -> str: return {USER: "Letter", APP: "Paint"}.get(w, f"window {w}")
    def process(self, w: int) -> str: return {APP: "paint", OTHER: "bank"}.get(w, "")
    def hung(self, _w: int) -> bool: return self.mute
    def rect(self, w: int) -> tuple[int, int, int, int]: return (0, 0, 900, 900) if w == USER else (1000, 0, 1900, 900)
    def dialog(self, w: int) -> int: return self.dialogs.get(w, w)
    def client(self, top: int) -> int: return top
    def top_at(self, x: int, y: int) -> int: return self.covered or {0: USER, 1: APP, 2: OTHER}.get(x // 1000, 0)
    def answer(self, windows: list[int], wait: float = 1.0) -> bool: return True

    def move(self, x: int, y: int) -> None:
        assert self.pair
        self.at = (x, y)
        self.note("move", x, y)

    def away(self, x: int, y: int) -> None: self.note("away", x, y)

    def under(self) -> Place:
        w = self.dialogs.get(APP, 0) if self.at[0] // 1000 == 1 and self.dialogs else self.top_at(*self.at)
        return Place(w, w, w + 0x10 if w else 0, bool(w) and self.at[1] >= 10)

    def top(self) -> int: return self.under().top

    def press(self, button: int, deepest: int) -> None:
        self.note("down", button, deepest)
        if self.menu_catches:
            self.catching = 2

    def release(self, button: int) -> None: self.note("up", button)
    def focus(self, w: int, on: bool) -> None: self.note("focus", w, on)
    def forget(self, app: int = 0) -> None: self.note("forget", app)
    def bring_back(self, w: int) -> None:
        self.front = w
        self.note("back", w)

    def tell_escape(self, w: int, _code: int) -> None:
        self.catching = max(0, self.catching - 1)
        self.note("told escape", w)

    def cursor(self) -> tuple[int, int]: return self.user_at
    def corners(self) -> list[tuple[int, int]]: return [(0, 0)]
    def user_presses(self) -> bool: return self.presses_now
    def caught(self) -> bool: return False
    def users_caught(self) -> bool: return self.catching > 0

    def key(self, code: int, down: bool) -> None:
        self.note("key", code, down)
        if code == 9 and down:
            self.catching = max(0, self.catching - 1)

    def wm_takes(self, _code: int, _mods: int) -> bool: return self.takes
    def layout(self) -> None: self.note("layout")
    def tidy(self) -> None: self.note("tidy")
    def find(self, keysym: int, _text: str = "") -> tuple[int, bool] | None: return (KEYS[keysym], False) if keysym in KEYS else None
    def parts(self, text: str) -> list[str]: return [text]
    def char(self, c: str, _window: int) -> tuple[int, bool]: return 1000 + ord(c.lower()), c.isupper()


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    monkeypatch.setattr(own, "_last", None)


@pytest.fixture
def x() -> FakeX:
    return FakeX()


@pytest.fixture
def hand(x):
    now = [100.0]
    h = XHand(x, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s), show=lambda *_: None)
    h.now = now
    h._keep_front = lambda front: x.note("watch", front)  # its own thread, tried under a real server
    yield h
    if h._timer is not None:
        h._timer.cancel()


class Pg:
    def position(self): return 7, 7
    def __getattr__(self, name):
        def used(*_a, **_kw): raise AssertionError(f"the user's own mouse or keyboard was used: {name}")
        return used


@pytest.fixture
def pg(hand):
    return OwnPointer(hand, Pg())


# ------------------------------------------------------------------ the mouse
def test_a_click_goes_to_what_lies_there_and_the_users_window_stays_in_front(x, hand, pg):
    with own.using(hand, None):
        pg.click(1200, 300)
    assert x.did("move", "down", "up", "focus") == [("move", 1200, 300), ("focus", APP, True), ("down", 1, APP + 0x10), ("up", 1)]
    assert x.front == USER and x.user_at == (500, 500) and hand.window == APP and hand.at == (1200, 300)
    assert hand.users_window() == (0, 0, 900, 900) and hand.types_elsewhere() and hand.window_now() == (APP, APP)


def test_buttons_double_click_and_wheel(x, hand, pg):
    with own.using(hand, None):
        pg.click(1200, 300, clicks=2, interval=0.06)
        pg.rightClick(1200, 300)
        pg.middleClick(1200, 300)
        pg.scroll(-2, 1200, 300)
        pg.hscroll(1, 1200, 300)
    assert [e[1] for e in x.did("down")] == [1, 1, 3, 2, 5, 5, 7]
    assert len(x.did("up")) == 7


def test_the_pointer_leaves_the_window_once_between_a_press_and_the_wheel(x, hand):
    """Firefox hears no wheel after a press until it has (#1827)."""
    hand.scroll(-1, 1200, 300)
    assert not x.did("away")
    hand.click(1200, 300)
    hand.scroll(-1, 1200, 300)
    hand.scroll(-1, 1200, 300)
    assert [e[0] for e in x.did("down", "away")] == ["down", "down", "away", "down", "down"] and x.did("away") == [("away", 1200, 300)]
    hand.click(1200, 300)
    hand.scroll(-1, 2200, 300)  # another window: it has left the first
    hand.mouse_down(1200, 300)
    hand.scroll(-1, 1200, 300)  # not with a button down
    assert len(x.did("away")) == 1


def test_a_stroke_goes_down_along_and_up(x, hand, pg):
    with own.using(hand, None):
        pg.mouseDown(1100, 100)
        pg.dragTo(1300, 200, duration=0.05, mouseDownUp=False)
        pg.mouseUp()
    kinds = [e[0] for e in x.did("move", "down", "up")]
    assert kinds[:2] == ["move", "down"] and kinds[-1] == "up" and kinds.count("move") > 3 and x.at == (1300, 200)


def test_a_step_that_ends_early_leaves_no_button_down(x, hand, pg):
    with pytest.raises(ValueError), own.using(hand, None):
        pg.mouseDown(1100, 100)
        raise ValueError
    assert x.log[-1] == ("up", 1) or ("up", 1) in x.log


def test_double_esc_lifts_the_button_at_once(x, hand):
    from alice.safety.killswitch import release_all_held

    hand.mouse_down(1100, 100)
    release_all_held()
    assert x.did("up") == [("up", 1)]
    hand.mouse_up()
    assert x.did("up") == [("up", 1)]


@pytest.mark.parametrize("at, why", [((3500, 100), "no window"), ((1200, 5), "title bar")])
def test_what_can_not_be_hers_is_refused_and_never_done_with_the_users_mouse(x, hand, pg, at, why):
    with pytest.raises(policy.BackgroundRefusalError, match=why), own.using(hand, None):
        pg.click(*at)
    assert not x.did("down")


def test_what_pyautogui_would_send_itself_is_refused(hand, pg):
    for name in ("moveRel", "keyDown", "hotkey", "write"):
        with pytest.raises(policy.BackgroundRefusalError):
            getattr(pg, name)
    assert pg.position() == (7, 7)


def test_an_app_that_does_not_respond_gets_nothing(x, hand):
    x.mute = True
    with pytest.raises(ToolError, match="does not respond"):
        hand.click(1200, 300)
    assert not x.did("down")
    x.mute = False


def test_a_thing_that_slides_away_is_let_go_beside_the_window(x, hand):
    hand.stands = lambda: False
    with pytest.raises(LetGo):
        hand.click(1200, 300)
    order = x.did("move", "down", "up")
    assert order[-3:] == [("move", 991, -9), ("up", 1), ("move", 1200, 300)]


def test_a_menu_that_takes_the_users_mouse_is_closed_and_said(x, hand, pg):
    """Qt catches every pointer for a menu, Tk the user's and their keyboard."""
    x.menu_catches = True
    with pytest.raises(policy.BackgroundRefusalError, match="take every mouse"), own.using(hand, None):
        pg.rightClick(1200, 300)
    assert not x.users_caught() and x.did("told escape") == [("told escape", APP)] and ("key", 9, True) in x.log


def test_a_menu_of_the_users_own_is_left_alone(x, hand):
    x.catching = 5  # open before her click
    hand.click(1200, 300)
    assert x.catching == 5
    x.catching, x.menu_catches, x.presses_now = 0, True, True  # or their own button is down
    hand.click(1200, 300)
    assert not x.did("told escape")


def test_a_click_of_the_users_in_the_same_moment_is_no_menu(x, hand):
    looks = iter([False, True, False])  # caught for as long as their button is down, and it went down between two looks
    x.users_caught = lambda: next(looks, False)
    hand.click(1200, 300)
    assert not x.did("key", "told escape")


@pytest.mark.parametrize("then", ["up", "move"])
def test_a_drag_that_holds_every_mouse_is_let_go_at_once(x, hand, then):
    hand.mouse_down(1100, 100)
    x.catching = 1
    with pytest.raises(NotOwn, match="the user's too"):
        hand.mouse_up() if then == "up" else hand.move(1110, 100)
    assert x.log.index(("key", 9, True)) < x.log.index(("up", 1)) and hand._down is None
    hand.mouse_up()  # what lies above lets go as well: nothing is down any more
    assert len(x.did("up")) == 1


def test_a_drag_goes_on_when_the_user_holds_their_own_mouse(x, hand):
    hand.mouse_down(1100, 100)
    x.catching, x.presses_now = 1, True  # it is their button that the pointer is caught by
    hand.move(1110, 100)
    x.catching, x.presses_now = 0, False
    hand.mouse_up()
    assert not x.did("told escape") and ("key", 9, True) not in x.log and len(x.did("up")) == 1


def test_the_users_pointer_in_a_corner_stops_her(x, hand, monkeypatch):
    class Stopped(Exception):
        pass

    monkeypatch.setattr(computer, "_pyautogui", lambda: NS(FailSafeException=Stopped))
    hand.click(1200, 300)
    x.user_at = (0, 0)
    with pytest.raises(Stopped):
        hand.click(1200, 300)


# ------------------------------------------------------------------ the keyboard
def test_text_goes_to_the_window_she_clicked(x, hand):
    hand.click(1200, 300)
    hand.text("aŞ\n")
    assert x.did("key") == [("key", 1097, True), ("key", 1097, False), ("key", 50, True), ("key", 1351, True), ("key", 1351, False),
                            ("key", 50, False), ("key", 36, True), ("key", 36, False)]
    assert x.front == USER


def test_a_combination_and_a_held_modifier(x, hand):
    hand.click(1200, 300)
    hand.keys(["ctrl", "s"], [1, 1])
    assert x.did("key") == [("key", 37, True), ("key", 1115, True), ("key", 1115, False), ("key", 37, False)]
    x.log.clear()
    up = hand.hold("shift")
    hand.click(1300, 300)
    assert hand.held_now() == ["shift"] and x.did("key") == [("key", 50, True)]
    up()
    assert x.did("key")[-1] == ("key", 50, False) and not hand.held_now()


@pytest.mark.parametrize("names", [["win"], ["alt", "tab"], ["alt", "f4"], ["ctrl", "alt", "t"], ["ctrl", "escape"]])
def test_the_desktops_own_shortcuts_are_refused(x, hand, names):
    """The window manager would do them to the window in front, the user's."""
    hand.click(1200, 300)
    with pytest.raises(NotOwn, match="desktop") as e:
        hand.keys(names, [1] * len(names))
    assert e.value.system and not x.did("key")


def test_a_shortcut_the_user_gave_the_desktop_is_refused(x, hand):
    hand.click(1200, 300)
    x.takes = True
    with pytest.raises(NotOwn, match="shortcut of the desktop"):
        hand.keys(["ctrl", "s"], [1, 1])
    assert not x.did("key")


def test_her_keys_go_where_her_pointer_is_so_a_covered_window_gets_none(x, hand):
    hand.click(1200, 300)
    x.covered = OTHER
    with pytest.raises(NotOwn, match="covered"):
        hand.text("secret")
    assert not x.did("key")


def test_typing_ends_when_another_window_comes_over_it(x, hand):
    hand.click(1200, 300)
    sent = x.key

    def key(code: int, down: bool) -> None:
        sent(code, down)
        if len(x.did("key")) == 4:
            x.covered = OTHER

    x.key = key
    with pytest.raises(ToolError, match="after 2 characters"):
        hand.text("abcdef")
    assert len(x.did("key")) == 4


def test_a_dialog_of_the_window_gets_the_keys(x, hand):
    hand.click(1200, 300)
    x.dialogs[APP] = DIALOG
    hand.text("a")
    assert ("focus", DIALOG, True) in x.log and len(x.did("key")) == 2


def test_when_the_user_goes_to_another_window_so_does_her_keyboard(x, hand):
    hand.click(1200, 300)
    assert hand.keyboard_window() == APP
    x.front = OTHER
    assert hand.keyboard_window() == OTHER
    x.front = USER
    x.closed = True
    assert hand.keyboard_window() == USER
    x.front = 0
    with pytest.raises(ToolError, match="click where to type"):
        hand.text("a")
    hand.turn_to(DIALOG)
    assert hand.keyboard_window() == DIALOG


def test_names_of_keys():
    assert XHand.codes(["ctrl", "f5", "ş", "nokey", "win"]) == [1, 1, 1, None, 1]


def test_the_tools_send_through_her_keyboard(x, hand):
    hand.click(1200, 300)
    with own.using(hand, None):
        computer.press_keys("ctrl+s")
        computer.type_text("ab")
        with pytest.raises(policy.BackgroundRefusalError, match="alt\\+tab"):
            computer.press_keys("alt+tab")
    assert [e[1] for e in x.did("key") if e[2]] == [37, 1115, 1097, 1098]


def test_an_app_the_user_keeps_from_her_gets_nothing(x, hand):
    """She works behind the window in front, so what is in front says nothing about where her input goes."""
    from alice.tools import hands

    ctx = NS(config=NS(data={"safety": {"never_capture_apps": ["bank"]}}), state={})
    hands._off_limits(ctx, hands.Step("click", [(1200, 300)]), hand)
    with pytest.raises(ToolError, match="keeps from ALICE"):
        hands._off_limits(ctx, hands.Step("click", [(2200, 300)]), hand)
    hand.click(1200, 300)
    hands._off_limits(ctx, hands.Step("type"), hand)
    hand.turn_to(OTHER)
    with pytest.raises(ToolError, match="keeps from ALICE"):
        hands._off_limits(ctx, hands.Step("type"), hand)


# ------------------------------------------------------------------ the pair comes and goes
def test_the_pair_goes_when_her_turn_is_over(x, hand):
    ctx = NS(state={own.STATE_KEY: hand})
    with own.using(hand, None):
        hand.click(1200, 300)
    assert x.pair and hand._timer is not None  # she goes on in a moment, or it goes by itself
    drive.turn_over(ctx, drive.UserTakeoverMonitor())
    assert not x.pair and x.did("gone") and hand._timer is None
    with own.using(hand, None):  # the next step has one again
        hand.click(1200, 300)
    assert x.pair


def test_it_goes_by_itself_when_nothing_comes(x, hand, monkeypatch):
    monkeypatch.setattr(x11, "IDLE", 0.01)
    with own.using(hand, None):
        hand.click(1200, 300)
    end = time.monotonic() + 5
    while x.pair and time.monotonic() < end:
        time.sleep(0.01)
    assert not x.pair


def test_it_does_not_go_in_the_middle_of_a_step_nor_under_an_app_that_hangs(x, hand, monkeypatch):
    monkeypatch.setattr(x11, "AGAIN", 60.0)
    x.ensure()
    x.mute = True  # an app of GTK's would be ended by its own toolkit if the pair went now
    hand.leave()
    assert x.pair and hand._timer is not None
    x.mute = False
    hand.leave()
    assert not x.pair


def test_what_she_held_is_let_go_when_it_goes(x, hand):
    hand.hold("ctrl")
    hand.mouse_down(1100, 100)
    hand.leave()
    assert ("up", 1) in x.log and x.did("key")[-1] == ("key", 37, False) and not x.pair


def test_the_end_of_alice(x, hand):
    hand.click(1200, 300)
    hand.free()
    assert [e[0] for e in x.log[-2:]] == ["gone", "tidy"] and not x.pair


def test_without_a_pair_the_reason_is_said(x, hand):
    x.fails = "this X server has no XInput 2"
    with pytest.raises(NotOwn, match="no XInput 2"):
        hand.click(1200, 300)


# ------------------------------------------------------------------ which system, which mode
def test_only_in_an_x11_session_and_only_in_background_mode(monkeypatch, x, hand):
    monkeypatch.setattr(own.sys, "platform", "linux")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(own, "_make", lambda: hand)
    config = NS(data={"drive": {"own_pointer": True}})
    ctx = NS(state={}, config=config)
    mode = ["background"]
    monkeypatch.setattr(policy, "current_mode", lambda c: mode[0])
    assert own.hand_for(ctx) is hand
    x.ensure()
    mode[0] = "drive"  # Drive works with the user's real mouse there, as before
    assert own.hand_for(ctx) is None and not x.pair
    mode[0] = "background"
    assert own.hand_for(NS(state={}, config=NS(data={"drive": {"own_pointer": False}}))) is None
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert not own.wanted(config)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("DISPLAY")
    assert not own.wanted(config)


def test_without_xinput_there_is_no_hand(monkeypatch):
    monkeypatch.setattr(own, "wanted", lambda config: True)
    monkeypatch.setattr(own.sys, "platform", "linux")
    monkeypatch.setattr(policy, "current_mode", lambda c: "background")

    def none() -> Any:
        raise OSError("no XInput 2")

    monkeypatch.setattr(own, "_make", none)
    assert own.hand_for(NS(state={}, config=None)) is None


def test_the_users_hand_in_her_window_is_seen(monkeypatch, x, hand):
    monkeypatch.setattr(drive.sys, "platform", "linux")
    assert drive._window_at((1200, 300)) is None  # no hand of hers: nobody can tell
    hand.click(1200, 300)
    monkeypatch.setattr(own, "_last", hand)
    assert drive._window_at((1200, 300)) == (APP, "Paint") and drive._window_at() == (USER, "Letter")
    x.title = lambda w: "ALICE Live"
    monkeypatch.setattr("alice.reflex.observers.BAR_TITLE", "ALICE Live")
    with pytest.raises(ToolError, match="own bar"), drive.clear_of_bar((1200, 300)):
        pass
    mon = drive.UserTakeoverMonitor(on_takeover=lambda: None)
    mon.within = hand.window_now
    mon.arm((0, 0))
    assert not mon.click(at=(500, 500)) and mon.click(at=(1200, 300))


# ------------------------------------------------------------------ a real server of the test's own
def _tools() -> str:
    if not sys.platform.startswith("linux"):
        return "X11 is Linux'"
    if missing := [t for t in ("Xvfb", "xkbcomp") if not shutil.which(t)]:
        return f"no {', '.join(missing)}"
    try:
        import Xlib  # noqa: F401
    except ImportError:
        return "no python-xlib"
    return ""


class App:
    """A window on a connection of its own, as an app's: what it hears is kept."""

    def __init__(self, title: str, x: int):
        from Xlib import X, display

        self.d = display.Display()
        s = self.d.screen()
        self.w = s.root.create_window(x, 100, 300, 300, 0, s.root_depth, X.InputOutput, X.CopyFromParent, override_redirect=True, event_mask=
                                      X.ButtonPressMask | X.ButtonReleaseMask | X.PointerMotionMask | X.KeyPressMask | X.FocusChangeMask)
        self.w.set_wm_name(title)
        state = self.d.intern_atom("WM_STATE")
        self.w.change_property(state, state, 32, [1, 0])  # as a window manager marks it; there is none in this test
        self.w.map()
        self.d.sync()
        self.heard: list[tuple[str, Any]] = []

    def listen(self) -> list[tuple[str, Any]]:
        from Xlib import X

        names = {X.ButtonPress: "down", X.ButtonRelease: "up", X.MotionNotify: "move", X.KeyPress: "key", X.FocusIn: "focus", X.FocusOut: "blur"}
        self.d.sync()
        while self.d.pending_events():
            e = self.d.next_event()
            if e.type == X.MappingNotify:
                self.d.refresh_keyboard_mapping(e)
            elif e.type in names:
                sym = self.d.keycode_to_keysym(e.detail, e.state & 1) if e.type == X.KeyPress else getattr(e, "detail", 0)
                self.heard.append((names[e.type], sym))
        return self.heard

    def only(self, kind: str) -> list[Any]:
        return [v for k, v in self.listen() if k == kind]


@pytest.fixture
def server(monkeypatch):
    if why := _tools():
        pytest.skip(why)
    out, into = os.pipe()
    p = subprocess.Popen(["Xvfb", "-displayfd", str(into), "-screen", "0", "800x600x24", "-noreset"], pass_fds=(into,), stderr=subprocess.DEVNULL)
    os.close(into)
    with os.fdopen(out) as f:
        number = f.readline().strip()
    if not number:
        p.kill()
        pytest.skip("Xvfb doesn't start here")
    monkeypatch.setenv("DISPLAY", f":{number}")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    yield number
    p.kill()
    p.wait(10)


def _alices(api: Any) -> list[str]:
    return [n for *_rest, n in api.devices() if "ALICE" in n]


def test_two_pairs_at_work_at_once(server):
    from Xlib import X, display

    mine, hers = App("Letter", 50), App("Paint", 400)
    user = display.Display()
    user.screen().root.warp_pointer(100, 200)
    mine.w.set_input_focus(X.RevertToPointerRoot, X.CurrentTime)
    mine.d.sync()
    code = user.keysym_to_keycode(ord("u"))
    typed, stop = [0], threading.Event()

    def types() -> None:
        while not stop.is_set():
            for kind in (X.KeyPress, X.KeyRelease):
                user.xtest_fake_input(kind, code)
            user.sync()
            typed[0] += 1
            time.sleep(0.005)

    t = threading.Thread(target=types)
    t.start()
    api = x11_api.X11()
    hand = XHand(api, show=lambda *_: None)
    try:
        hand.begin()
        hand.click(500, 200, clicks=2, interval=0.05)
        hand.click(500, 200, "right")
        hand.scroll(-2, 500, 200)
        hand.mouse_down(420, 120)
        for n in range(20):
            hand.move(420 + 5 * n, 120 + 3 * n)
        hand.mouse_up()
        assert api.active() == 0 and _alices(api)
        hand.window, hand._window_since, hand._front_then = hers.w.id, hand.clock(), 0
        hand.text("aŞ щ")
        hand.keys(["ctrl", "s"], [1, 1])
        hand.end()
        assert api.cursor() == (100, 200)
        hand.leave()
        assert not _alices(api) and api.pair is None
        assert len(api._spare) == 2
        hers.listen()  # while the letters its layout has not are on their keys
    finally:
        stop.set()
        t.join()
        hand.free()
    assert not api._spare and not api.find(0x1000449)
    assert hers.only("down") == [1, 1, 3, 5, 5, 1] == hers.only("up")
    assert len(hers.only("move")) >= 20
    letters = [k for k in hers.only("key") if k < 0xFFE0 or k > 0xFFEE]
    assert letters == [ord("a"), 0x100015E, 0x20, 0x1000449, ord("s")]
    time.sleep(0.1)
    assert mine.only("key") == [ord("u")] * typed[0] and typed[0] > 20 and "blur" not in [k for k, _v in mine.heard]


def test_more_strange_letters_than_there_are_keys_for(server):
    hers = App("Paint", 400)
    hand = XHand(x11_api.X11(), show=lambda *_: None)
    text = "".join(chr(0x430 + n) for n in range(32)) * 2  # the Cyrillic alphabet, on an American keyboard
    stop = threading.Event()

    def reads() -> None:  # as an app does, all the time
        while not stop.is_set():
            hers.listen()
            time.sleep(0.005)

    t = threading.Thread(target=reads)
    t.start()
    try:
        hand.begin()
        hand.click(500, 200)
        hand.text(text)
        hand.end()
        time.sleep(0.3)
    finally:
        stop.set()
        t.join()
        hand.free()
    heard = [k for k in hers.only("key") if k < 0xFFE0 or k > 0xFFEE]
    assert len(hand.api._free) < 32 and heard == [0x1000000 | ord(c) for c in text]


def test_what_a_crash_left_behind_goes_at_the_next_start(server):
    code = ("from alice.modes.own.x11_api import X11; import os; a = X11(); a.ensure(); a.h.xtest_fake_input(4, 1); a.h.sync(); "
            "print(a.name, flush=True); os._exit(1)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=os.getcwd())
    assert done.stdout.startswith("ALICE "), done.stderr
    api = x11_api.X11()
    assert len(_alices(api)) == 4
    own.clean()
    assert not _alices(api)


def test_the_pair_of_another_alice_that_runs_is_left_alone(server):
    one, two = x11_api.X11(), x11_api.X11()
    one.ensure()
    assert two.clean() == [] and _alices(two)
    two.ensure()  # nor do two chats get into each other's way
    assert len(_alices(two)) == 8 and one.pair != two.pair and two.drop() and len(_alices(two)) == 4
    assert one.drop() and one.drop() and not _alices(two)
