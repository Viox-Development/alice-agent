"""ALICE's own mouse and keyboard on Windows (#1747), over a fake of the Windows calls: no window, no input, any OS."""

from __future__ import annotations

import threading
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace as NS
from typing import Any

import pytest

from alice.modes import drive, own, policy
from alice.modes.own import LetGo, NotOwn
from alice.modes.own import api as w
from alice.modes.own.hand import ELEMENT, MESSAGE, MISSES, PRESS, TOUCH, Hand
from alice.modes.own.pointer import OwnPointer
from alice.tools.base import ToolError

USER, CHROME, PAINT, WPF, DIALOG = 1, 100, 200, 300, 400


@pytest.fixture(autouse=True)
def no_hand_from_before(monkeypatch):
    """The hand that was used last is remembered for the whole process: another test must not find this one's."""
    monkeypatch.setattr(own, "_last", None)


class FakeWindows:
    """The user is in window USER at the left; ALICE's targets are at the right."""

    def __init__(self) -> None:
        self.frame = False  # the point is on a menu bar or a title bar
        self.patience: list[float] = []  # how long each wait for a busy window may take
        self.classes = {USER: "Notepad", CHROME: "Chrome_WidgetWin_1", 101: "Chrome_RenderWidgetHostHWND", PAINT: "MSPaintApp",
                        201: "Microsoft.UI.Content.DesktopChildSiteBridge", WPF: "HwndWrapper[App;;1]", DIALOG: "#32770", 999: "CLIPBRDWNDCLASS"}
        self.places = {CHROME: 101, PAINT: 201, WPF: WPF, USER: USER}
        self.front, self.pointer_at, self.sent, self.fingers, self.state = USER, (10, 10), [], [], set()
        self.shared: list[int] = []
        self.capture: dict[int, int] = {}
        self.refuses: set[int] = set()
        self.comes_to_front = False
        self.kept_back: list[int] = []
        self.full = self.keeps = False
        self.hidden: set[int] = set()
        self.shields: list[int] = []
        self.over = 0
        self.raised: list[int] = []

    def foreground(self) -> int: return self.front
    def window_at(self, x: int, y: int) -> int: return self.places.get(x // 1000 * 100 or USER, 0)
    def root(self, h: int) -> int: return h if h in (USER, DIALOG) else h // 100 * 100
    def popup(self, h: int) -> int: return h
    def child(self, h: int, _cls: str) -> int: return 0
    def alive(self, h: int) -> bool: return bool(h)
    def hung(self, _h: int) -> bool: return False
    def cls(self, h: int) -> str: return self.classes.get(h, "")
    def title(self, h: int) -> str: return f"window {h}"
    def pid(self, h: int) -> int: return self.root(h)
    def rect(self, h: int) -> tuple[int, int, int, int]: return (0, 0, 900, 900) if h == USER else (1000, 0, 1900, 900)
    def client(self, _h: int, x: int, y: int) -> tuple[int, int]: return x % 1000, y
    def on_frame(self, _h: int, _x: int, y: int) -> bool: return y < 0 or self.frame
    def gui(self, h: int) -> tuple[int, int]: return self.places.get(self.root(h), h), self.capture.get(self.root(h), 0)
    def hides_text(self, h: int) -> bool: return h in self.hidden
    def covers_screen(self, _h: int) -> bool: return self.full
    def stays_on_top(self, _h: int) -> bool: return False
    def above(self, _h: int) -> set[int]: return set(self.raised)
    def raise_quietly(self, h: int) -> None: self.raised.append(h)
    def confines(self, _h: int) -> bool: return self.keeps
    def scan(self, _vk: int) -> int: return 30
    def caught_up(self, _h: int, patience: float = 0.5) -> bool:
        self.patience.append(patience)
        return True

    def shield(self, root: int, _x: int = 0, _y: int = 0) -> None:
        self.shields.append(root)

    def activate(self, _h: int) -> None: pass
    def cursor(self) -> tuple[int, int]: return self.pointer_at
    def put_cursor(self, x: int, y: int) -> None: self.pointer_at = (x, y)
    def corners(self) -> list[tuple[int, int]]: return [(0, 0)]
    def user_presses(self) -> bool: return False

    def post(self, h: int, msg: int, wp: int, _lp: int, held: Any = None) -> bool:
        if held is not None:
            self.held(*held)
        if h in self.refuses:
            return False
        self.sent.append((h, msg, wp, frozenset(self.state)))
        if h == 999 and msg == w.WM_KEYDOWN and wp == 0x1B:
            self.capture.clear()
        if self.comes_to_front:
            self.front = self.root(h)
        return True

    def share(self, h: int, on: bool) -> bool:
        self.shared.append(h) if on else self.shared.remove(h)
        return True

    def held(self, keys: tuple[int, ...], down: bool) -> None:
        self.state = self.state | set(keys) if down else self.state - set(keys)

    @contextmanager
    def not_to_front(self, root: int) -> Any:
        self.kept_back.append(root)
        yield

    def bring_back(self, h: int) -> bool:
        self.front = h
        return True

    def pointer(self, kind: int, x: int, y: int, flags: int) -> None:
        self.fingers.append((kind, x, y, flags))

    def of(self, *msgs: int) -> list[tuple[int, int, int, frozenset[int]]]:
        return [m for m in self.sent if m[1] in msgs]


class Elements:
    def __init__(self) -> None:
        self.pressed: list[tuple[int, int]] = []
        self.offers = True

    def press(self, x: int, y: int) -> bool:
        self.pressed.append((x, y))
        return self.offers

    def scroll(self, *_a: Any) -> bool: return self.offers
    def focus(self, *_a: Any) -> bool: return False
    def write(self, *_a: Any) -> bool: return False
    def field(self, *_a: Any) -> tuple[str, str]: return "", ""


@pytest.fixture
def win() -> FakeWindows:
    return FakeWindows()


@pytest.fixture
def hand(win: FakeWindows) -> Any:
    h = Hand(win, sleep=lambda s: None, elements=Elements(), show=lambda x, y: None)
    h.borrow = nullcontext
    yield h
    h.rest()


class RealMouse:
    """pyautogui, i.e. the user's own pointer."""

    def __init__(self) -> None:
        self.did: list[tuple[Any, ...]] = []

    def position(self) -> tuple[int, int]:
        return 10, 10

    def __getattr__(self, name: str) -> Any:
        return lambda *a, **_kw: self.did.append((name, *a))


# ---------------------------------------------------------------------- the user's stay theirs


def test_a_click_goes_to_the_window_and_the_users_pointer_and_front_stay(win, hand):
    hand.click(1050, 60)
    downs, ups = win.of(0x0201), win.of(0x0202)
    assert [d[0] for d in downs] == [101] and len(ups) == 1
    assert 0x01 in downs[0][3]  # the app that asks whether the button is down is told so
    assert win.pointer_at == (10, 10) and win.front == USER
    assert not win.state and not win.shared  # and nothing stays held


def test_an_app_that_comes_to_the_front_by_itself_goes_back(win, hand):
    win.comes_to_front = True
    hand.click(1050, 60)
    assert win.front == USER


def test_a_drag_holds_the_button_all_the_way(win, hand):
    hand.mouse_down(1010, 10)
    for x in range(1020, 1060, 10):
        hand.move(x, 10)
    hand.mouse_up()
    moves = [m for m in win.of(w.WM_MOUSEMOVE) if m[2] == 1]
    assert len(moves) == 4 and all(0x01 in m[3] for m in moves)
    assert not win.state and not win.shared and win.pointer_at == (10, 10)


def test_a_double_click_is_one(win, hand):
    hand.click(1050, 60, clicks=2)
    assert [m[1] for m in win.sent if m[1] in (0x0201, 0x0202, 0x0203)] == [0x0201, 0x0202, 0x0203, 0x0202]


def test_a_double_click_where_the_users_pointer_lies_too(win, hand, monkeypatch):
    """A browser counts no press that goes up in the same millisecond: down and up need a moment between them, and the user's
    pointer is kept out for that long."""
    win.pointer_at = (1060, 70)
    covers, rests = [], []
    monkeypatch.setattr(win, "shield", lambda root, *at: covers.append((root, len(win.sent))), raising=False)
    sleep = hand.sleep
    monkeypatch.setattr(hand, "sleep", lambda s: rests.append((win.sent[-1][1] if win.sent else 0, s)) or sleep(s))
    hand.click(1050, 60, clicks=2)
    assert covers[0][0] and covers[-1] == (0, len(win.sent)) and (0x0201, PRESS) in rests and (0x0203, PRESS) in rests
    covers.clear()
    hand.click(1050, 60)
    assert not covers  # one click has no need of it
    win.classes.update({101: "Button", 100: "TkTopLevel"})  # but Tk asks the system whether a button is down whenever it hears of a pointer
    hand.click(1050, 60)
    assert covers[0][0] and covers[-1][0] == 0


def test_a_click_is_let_go_beside_what_slid_away_under_it(win, hand, monkeypatch):
    win.pointer_at = (1060, 70)
    ups, post = [], win.post
    monkeypatch.setattr(win, "post", lambda h, msg, wp, lp, held=None: post(h, msg, wp, lp, held) and (msg != 0x0202 or ups.append(lp) is None))
    for there in (True, False):
        hand.stands, hand.slides = (lambda there=there: win.state and there), True  # it is asked while the button is down
        with nullcontext() if there else pytest.raises(LetGo):
            hand.click(1050, 60)
        assert win.shields[-1] == 0 and not win.state and not win.shared
    inside, outside = ups
    assert inside & 0xFFFF == 50 and outside & 0xFFFF == 0x10000 - 9 == outside >> 16
    ups.clear()
    hand.stands = lambda: False
    hand.click(1050, 60, clicks=2)  # not in the middle of two
    assert len(ups) == 2


@pytest.mark.parametrize("users", [(1060, 70), (5, 5)])
def test_the_button_counts_as_down_only_together_with_its_message(win, hand, monkeypatch, users):
    """Tk looks for itself now and then: a button that is down before its message came would be taken for one pressed elsewhere."""
    alone, post, count = [], win.post, win.held

    def together(h: int, msg: int, wp: int, lp: int, held: Any = None) -> bool:
        if held is not None:
            count(*held)
        return post(h, msg, wp, lp)

    monkeypatch.setattr(win, "post", together)
    monkeypatch.setattr(win, "held", lambda keys, down: (alone.append((keys, down)), count(keys, down)))
    win.pointer_at = users
    hand.click(1050, 60)
    hand.click(1050, 60, clicks=2)
    hand.mouse_down(1050, 60)
    hand.mouse_up()
    assert not [keys for keys, down in alone if down and 0x01 in keys]
    presses = win.of(0x0201, 0x0203)
    assert len(presses) == 4 and all(0x01 in m[3] for m in presses) and not win.state


def test_only_the_real_pointer_lies_over_a_thing(win, hand):
    with pytest.raises(NotOwn):
        hand.hovers(1050, 60)
    hand.mouse_down(1050, 60)
    hand.hovers(1055, 60)  # carrying is hers


def test_keys_and_text_go_where_she_clicked_not_where_the_user_types(win, hand):
    hand.click(1050, 60)
    hand.keys(["ctrl", "s"], [0x11, 0x53])
    hand.text("Şu 5₺\nok")
    assert {m[0] for m in win.of(w.WM_KEYDOWN, w.WM_CHAR)} == {101}
    s = next(m for m in win.of(w.WM_KEYDOWN) if m[2] == 0x53)
    assert 0x11 in s[3]
    assert "".join(chr(m[2]) for m in win.of(w.WM_CHAR)) == "Şu 5₺ok"
    assert 0x0D in [m[2] for m in win.of(w.WM_KEYDOWN)]
    assert not win.state and not win.shared


def test_her_keyboard_follows_the_user_when_they_go_to_another_window(win, hand):
    hand.click(1050, 60)
    assert hand.keyboard_window() == CHROME
    win.front = DIALOG
    assert hand.keyboard_window() == DIALOG


# ---------------------------------------------------------------------- windows that take no messages


def test_a_winui_window_is_touched_and_kept_back(win, hand):
    hand.click(2050, 60)
    kinds = {f[0] for f in win.fingers}
    assert kinds == {w.PT_TOUCH} and PAINT in win.kept_back
    assert win.fingers[0][3] & w.DOWN and win.fingers[-1][3] & w.UP
    assert not win.of(0x0201)


def test_a_finger_that_takes_the_users_pointer_with_it_gives_it_back(win, hand):
    def pointer(_kind: int, x: int, y: int, _flags: int) -> None:
        win.pointer_at = (x, y)

    win.pointer = pointer
    hand.elements.offers = False
    hand.click(3050, 60)
    assert win.pointer_at == (10, 10)


def test_a_wpf_drag_is_not_hers(win, hand):
    with pytest.raises(NotOwn):
        hand.mouse_down(3050, 60)
    assert not win.sent and not win.fingers


def test_drag_and_drop_is_taken_back_and_done_with_the_real_mouse(win, hand):
    real = RealMouse()
    p = OwnPointer(hand, real)
    p.mouseDown(1010, 10)
    win.capture[CHROME] = 999
    p.dragTo(1040, 10, mouseDownUp=False)
    p.dragTo(1050, 20, mouseDownUp=False)
    p.mouseUp()
    assert win.of(w.WM_KEYDOWN)[0][0] == 999  # Esc: nothing was dropped at the user's pointer
    names = [d[0] for d in real.did]
    assert names[0] == "moveTo" and names[1] == "mouseDown" and names[-1] == "mouseUp"
    assert ("dragTo", 1050, 20) in real.did
    assert not win.state and not win.shared


# ---------------------------------------------------------------------- what an app takes is learned


def test_an_app_that_shows_nothing_gets_the_real_mouse_after_a_while(win, hand):
    real = RealMouse()
    p = OwnPointer(hand, real)
    for _ in range(MISSES):
        p.click(1050, 60)
        hand.verdict(False)
    assert not real.did
    p.click(1050, 60)
    assert real.did == [("click", 1050, 60)]


def test_an_app_that_answered_once_is_not_given_up_for_a_click_on_nothing(win, hand):
    p = OwnPointer(hand, RealMouse())
    p.click(1050, 60)
    hand.verdict(True)
    for _ in range(6):
        p.click(1050, 60)
        hand.verdict(False)
    assert not p._pg.did


def test_an_app_that_took_nothing_is_tried_again_later(win):
    now = [0.0]
    h = Hand(win, clock=lambda: now[0], sleep=lambda s: None, elements=Elements(), show=lambda x, y: None)
    h.borrow = nullcontext
    for _ in range(MISSES):
        h.click(1050, 60)
        h.verdict(False)
    with pytest.raises(NotOwn):
        h.click(1050, 60)
    now[0] = 1000.0
    h.click(1050, 60)


def test_a_touch_that_shows_nothing_becomes_a_press_of_the_element(win, hand):
    assert hand.ways(201, "click") == (TOUCH, ELEMENT) and hand.ways(101, "click") == (MESSAGE,)
    for _ in range(MISSES):
        hand.click(2050, 60)
        hand.verdict(False)
    hand.click(2050, 60)
    assert hand.elements.pressed == [(2050, 60)]


@pytest.mark.parametrize("trait", ["full", "keeps"])
def test_a_game_in_front_gets_the_real_mouse_and_keyboard(win, hand, trait):
    win.front = CHROME
    setattr(win, trait, True)
    with pytest.raises(NotOwn):
        hand.click(1050, 60)
    with pytest.raises(NotOwn):
        hand.keys(["w"], [0x57], 1.0)
    assert not win.sent


@pytest.mark.parametrize("names, vks", [(["win"], [0x5B]), (["alt", "tab"], [0x12, 0x09]), (["win", "d"], [0x5B, 0x44])])
def test_windows_own_keys_are_not_hers(win, hand, names, vks):
    with pytest.raises(NotOwn):
        hand.keys(names, vks)
    assert not win.sent


# ---------------------------------------------------------------------- it never claims what did not happen


def test_background_mode_refuses_what_is_not_hers(win, hand):
    hand.borrow = None
    real = RealMouse()
    with pytest.raises(policy.ModeRefusalError, match="Drive mode"):
        OwnPointer(hand, real).mouseDown(3050, 60)
    assert not real.did


def test_an_administrators_window_is_said(win, hand):
    win.refuses.add(101)
    with pytest.raises(ToolError, match="administrator"):
        hand.click(1050, 60)
    assert not win.state and not win.shared


def test_the_corner_stops_her_too(win, hand):
    hand.click(1050, 60)
    win.pointer_at = (0, 0)
    pyautogui = pytest.importorskip("pyautogui", exc_type=Exception)
    with pytest.raises(pyautogui.FailSafeException):
        hand.click(1050, 60)


def test_only_passing_through_a_corner_does_not_stop_her(win, hand):
    hand.click(1050, 60)
    win.pointer_at, slept = (0, 0), []
    hand.sleep = lambda s: (slept.append(s), setattr(win, "pointer_at", (300, 300)) if len(slept) == 3 else None)
    hand.click(1050, 60)
    assert len(win.of(0x0202)) == 2


def test_with_her_own_hand_nothing_the_user_does_takes_over(monkeypatch):
    m = drive.UserTakeoverMonitor(on_takeover=lambda: None)
    monkeypatch.setattr(m, "listen", lambda: True)
    monkeypatch.setattr(drive, "drive_allowed", lambda config: True)
    monkeypatch.setattr("alice.safety.killswitch.live_blocked_reason", lambda config: "")
    monkeypatch.setattr(drive, "_window_at", lambda at: (CHROME, ""))
    ctx = NS(config=NS(data={}), state={})
    drive.before_input(ctx, m, NS(window=CHROME))
    m.mouse(5.0, 5.0)
    assert not m.mouse(900.0, 700.0) and not m.click(at=(1050.0, 60.0)) and not m.key("a") and not m.taken
    drive.before_input(ctx, m)  # the user's own mouse
    m.anchor = (5.0, 5.0)
    assert m.mouse(900.0, 700.0) and m.taken


def test_double_esc_lifts_the_button_at_once(win, hand):
    from alice.safety.killswitch import held_tracker

    hand.mouse_down(1010, 10)
    held_tracker.release_all()
    assert len(win.of(0x0202)) == 1
    hand.mouse_up()
    assert len(win.of(0x0202)) == 1 and not win.state and not win.shared


def test_a_field_that_hides_its_text_is_known_behind_the_users_window(win, hand):
    hand.click(1050, 60)
    win.hidden.add(101)
    assert hand.types_elsewhere() and hand.field() == ("", "password")


# ---------------------------------------------------------------------- who has control


def test_only_the_window_she_works_in_is_taken_over(monkeypatch):
    m = drive.UserTakeoverMonitor()
    took: list[str] = []
    monkeypatch.setattr(m, "_take", lambda why, **_kw: bool(took.append(why)) or True)
    monkeypatch.setattr(m, "own_window", lambda at: False)
    m.anchor, m.within = (5.0, 5.0), lambda: (CHROME,)
    where = {"window": USER}
    monkeypatch.setattr(drive, "_window_at", lambda at: (where["window"], ""))
    monkeypatch.setattr(m, "_ignored", lambda injected, sure=False: False)
    m.mouse(700.0, 700.0, False)
    m.key("a", False)
    assert took == []
    where["window"] = CHROME
    m.click(False, (1050.0, 60.0))
    assert len(took) == 1


def test_the_modes_let_her_own_hand_through_only_where_she_has_one(monkeypatch):
    from alice import feature_flags

    monkeypatch.setattr(policy, "current_mode", lambda ctx: "background")
    monkeypatch.setattr(feature_flags, "enabled", lambda name: True)
    monkeypatch.setattr(own, "hand_for", lambda ctx: None)
    with pytest.raises(policy.ModeRefusalError):
        policy.guard(NS(), "hands", "hands")
    monkeypatch.setattr(own, "hand_for", lambda ctx: object())
    policy.guard(NS(), "hands", "hands")
    with pytest.raises(policy.ModeRefusalError):
        policy.guard(NS(), "reflex", "run")
    monkeypatch.setattr(feature_flags, "enabled", lambda name: False)
    with pytest.raises(policy.ModeRefusalError):
        policy.guard(NS(), "hands", "hands")


@pytest.mark.parametrize("value, yes", [(True, True), (None, True), (False, False), ("false", False)])
def test_the_setting(monkeypatch, value, yes):
    for system in ("win32", "darwin"):
        monkeypatch.setattr(own.sys, "platform", system)
        assert own.wanted(NS(data={"drive": {} if value is None else {"own_pointer": value}})) is yes
    monkeypatch.setattr(own.sys, "platform", "freebsd14")
    assert own.wanted(NS(data={})) is False


def test_the_users_window_is_left_out_of_what_changed(win, hand):
    hand.click(1050, 60)
    assert hand.users_window() == (0, 0, 900, 900)
    win.front = CHROME
    assert hand.users_window() is None


def test_a_stroke_that_is_not_hers_is_done_again_as_a_whole(win, hand, monkeypatch):
    """The grip, the pace and the letting go of hands.py belong together: not half by her mouse and half by the real one."""
    real, sent = RealMouse(), []

    def send() -> None:
        p = own.wrap(real)
        sent.append(p is real)
        p.mouseDown(1010, 10)
        win.capture[CHROME] = 999
        p.dragTo(1040, 10, mouseDownUp=False)
        p.mouseUp()

    with own.using(hand, nullcontext):
        own.stroke(send)
    assert sent == [False, True]
    assert [d[0] for d in real.did] == ["mouseDown", "dragTo", "mouseUp"]


def test_the_users_pointer_over_the_same_window_is_not_heard_in_a_drag(win, hand):
    hand.mouse_down(1010, 10)
    assert win.shields == [CHROME]
    assert [m[1] for m in win.sent] == [w.WM_MOUSEMOVE, w.WM_MOUSEMOVE, 0x0201]  # on the thing again right before the press
    hand.mouse_up()
    assert win.shields[-1] == 0
    win.shields.clear()
    hand.click(1050, 60)
    assert not win.shields  # the user's is elsewhere
    win.pointer_at = (1500, 500)
    win.sent.clear()
    hand.click(1050, 60)
    # no pause between them: an app takes these before it looks where the real pointer has gone
    assert [m[1] for m in win.sent][-4:] == [w.WM_MOUSEMOVE, 0x0201, 0x0202, w.WM_MOUSEMOVE]


def test_the_button_counts_as_up_before_the_app_takes_the_up(win, hand):
    """Tk asks for the button itself: with it still held there was no release, and no menu under the right button."""
    hand.click(1050, 60, "right")
    assert win.of(0x0204)[0][3] == {0x02} and not win.of(0x0205)[0][3]
    hand.mouse_down(1010, 10)
    hand.mouse_up()
    assert win.of(0x0201)[-1][3] == {0x01} and not win.of(0x0202)[-1][3]


def test_a_line_of_a_menu_that_closes_under_the_press_is_done_and_the_keyboard_stays_with_its_window(win, hand, monkeypatch):
    menu, gone = 150, set()
    monkeypatch.setattr(win, "alive", lambda h: bool(h) and h not in gone)
    monkeypatch.setattr(win, "root", lambda h: menu if h == menu else FakeWindows.root(win, h))
    monkeypatch.setattr(win, "pid", lambda _h: 7)
    hand.click(1050, 60, "right")
    monkeypatch.setattr(win, "window_at", lambda _x, _y: menu)
    post = win.post

    def closes(h: int, msg: int, wp: int, lp: int, held: Any = None) -> bool:
        if msg == 0x0201:
            gone.add(h)
            return post(h, msg, wp, lp, held)
        return h not in gone and post(h, msg, wp, lp, held)
    monkeypatch.setattr(win, "post", closes)
    hand.click(1060, 90)  # no "it has just been closed"
    assert hand.keyboard_window() == CHROME


def test_the_keyboard_is_back_in_the_window_a_list_dropped_down_from(win, hand, monkeypatch):
    alive = {CHROME, 150, USER}
    monkeypatch.setattr(win, "alive", lambda h: h in alive)
    monkeypatch.setattr(win, "root", lambda h: 150 if h == 150 else FakeWindows.root(win, h))
    monkeypatch.setattr(win, "pid", lambda _h: 7)
    hand.click(1050, 60)
    monkeypatch.setattr(win, "window_at", lambda _x, _y: 150)
    hand.click(1060, 90)
    assert hand.keyboard_window() == 150
    alive.discard(150)
    assert hand.keyboard_window() == CHROME


def test_a_window_that_keeps_itself_on_top_with_the_users_pointer_on_it_gets_the_real_mouse_for_the_stroke(win, hand, monkeypatch):
    """It raised itself over the shield, and every line went by the user's pointer."""
    monkeypatch.setattr(win, "stays_on_top", lambda _h: True)
    hand.mouse_down(1010, 10)  # the user is elsewhere: hers, and covered again after the press
    hand.mouse_up()
    assert win.shields == [CHROME, CHROME, 0]
    win.pointer_at = (1500, 500)
    with pytest.raises(NotOwn, match="keeps itself on top"):
        hand.mouse_down(1010, 10)
    assert win.shields == [CHROME, CHROME, 0] and hand._down is None


@pytest.mark.parametrize("press", ["click", "mouse_down"])
@pytest.mark.parametrize("last", [0, 1])
def test_the_sheet_goes_away_also_when_the_window_has_gone_meanwhile(win, hand, monkeypatch, press, last):
    """It stayed over the window, where nobody sees it, and kept the user's own clicks from it."""
    n, post = iter(range(9)), win.post
    monkeypatch.setattr(win, "post", lambda *a: next(n) < last and post(*a))
    win.pointer_at = (1500, 500)
    hand.stands, hand.slides = lambda: True, True
    with pytest.raises(ToolError):
        getattr(hand, press)(1010, 10)
    assert win.shields[0] == CHROME and win.shields[-1] == 0 and hand._down is None and not win.state and not win.shared


def test_the_users_pointer_is_kept_out_of_a_click_only_where_something_has_just_slid(win, hand, monkeypatch):
    monkeypatch.setattr(win, "stays_on_top", lambda _h: True)
    win.pointer_at = (1500, 500)
    hand.stands = lambda: True
    hand.click(1010, 10)
    assert not win.shields, "a menu that the user's pointer holds open would close"
    hand.slides = True
    hand.click(1010, 10)
    assert win.shields == [CHROME, CHROME, 0]


def test_a_browser_is_looked_at_with_the_button_down_also_under_the_users_pointer(win, hand, monkeypatch):
    """No sheet is needed for it, so a menu that the pointer holds open stays."""
    win.pointer_at = (1500, 500)
    asked = []
    hand.stands, hand.many = lambda: not asked.append(len(win.of(0x0202))), True
    monkeypatch.setattr(win, "cls", lambda _h: "Chrome_RenderWidgetHostHWND")
    hand.click(1050, 60)
    assert asked == [0] and len(win.of(0x0202)) == 1 and not win.shields
    hand.many = False  # a place on a map: the way to the user's pointer would be a drag
    hand.click(1050, 60)
    hand.many = True
    monkeypatch.setattr(win, "cls", lambda _h: "Button")  # one that looks where the real pointer is: down and up go out as one
    hand.click(1050, 60)
    assert asked == [0] and not win.shields


def test_a_drawn_line_never_moves_the_users_pointer(win, hand, monkeypatch):
    """Her pointer passes on what it doesn't know, its name too: taken for pyautogui, the corners went out by the real mouse."""
    from alice.tools import hands, pace

    monkeypatch.setattr(pace, "every_move", lambda *_a: pytest.fail("that is the user's mouse"))
    real = RealMouse()
    real.__name__ = "pyautogui"
    step = hands.Step("drag", [(1010, 10), (1020, 20), (1030, 10)], said=3, press=0.0, grip=0.0, corners=pace.WINDOWS[0])
    hands._drag(NS(cancelled=lambda: False, config=NS(data={}), state={}), OwnPointer(hand, real), step)
    assert len(win.of(w.WM_MOUSEMOVE)) >= 3 and not real.did and win.pointer_at == (10, 10)


def test_her_window_that_lay_before_the_users_is_there_again_after_a_step_with_the_real_mouse(win, hand):
    win.raised = [CHROME]  # it stays on top, and the user is in one behind it
    with hand.lent(False):
        win.front = CHROME
    assert win.front == USER and win.raised == [CHROME, CHROME]
    win.raised = []
    with hand.lent(False):
        win.front = CHROME
    assert win.front == USER and not win.raised


def test_a_window_that_opens_from_her_click_is_seen_and_the_keyboard_stays_with_the_user(win, hand, monkeypatch):
    rects = {CHROME: (1000, 0, 1900, 900), USER: (0, 0, 900, 900), 150: (100, 100, 500, 500)}
    monkeypatch.setattr(win, "rect", lambda h: rects[h])
    monkeypatch.setattr(win, "root", lambda h: 150 if h == 150 else FakeWindows.root(win, h))
    monkeypatch.setattr(win, "pid", lambda h: CHROME if h == 150 else FakeWindows.root(win, h))
    hand.click(1050, 60)
    win.front = 150  # a dialog of that app
    assert hand._front() == USER and win.front == USER and win.raised == [150]
    win.raised.clear()
    win.front = CHROME  # the app itself: back behind
    assert hand._front() == USER and not win.raised
    rects[USER] = (900, 0, 1920, 1000)  # she could press there, so it lay before the user's
    win.front = CHROME
    assert hand._front() == USER and win.raised == [CHROME]


def test_a_click_that_only_would_have_brought_a_window_forward_does_that_without_the_keyboard(win, hand, monkeypatch):
    rects = {CHROME: (1000, 0, 1900, 900), USER: (1300, 300, 1700, 700)}
    monkeypatch.setattr(win, "rect", lambda h: rects[h])
    hand.click(1050, 60)
    hand.verdict(True)
    assert not win.raised  # it did something where it stands
    hand.click(1050, 60)
    hand.verdict(False)
    assert win.raised == [CHROME] and win.front == USER and not hand._misses
    rects[USER] = (0, 0, 900, 900)
    win.raised.clear()
    hand.click(1050, 60)
    hand.verdict(False)
    assert not win.raised  # nothing lies over it


def test_a_line_of_windows_own_menu_is_pressed_by_what_it_offers(win, hand):
    """A menu asks where the pointer was when the message was sent, and that is the user's: a click closed it."""
    win.classes[CHROME] = "#32768"
    win.classes[101] = "#32768"
    hand.click(1050, 60)
    assert hand.elements.pressed == [(1050, 60)] and not win.of(0x0201)


def test_keys_of_the_real_keyboard_go_to_her_window_and_the_user_gets_theirs_back(win, hand):
    hand.click(1050, 60)
    hand._misses[(hand._app(CHROME), "keys")] = (MISSES, hand.clock())
    fronts = []
    with own.using(hand, nullcontext):
        own.pressed(["left"], [0x25], None, None, lambda: fronts.append(win.front))
    assert fronts == [CHROME] and win.front == USER


def test_a_toolkit_that_asks_for_the_pointer_itself_gets_the_real_one_for_a_drag(win, hand):
    win.classes[CHROME] = "TkTopLevel"
    hand.click(1050, 60)
    with pytest.raises(NotOwn):
        hand.mouse_down(1050, 60)
    with pytest.raises(NotOwn):
        hand.hovers(1050, 60)


def test_her_window_counts_as_the_one_she_typed_in_last(win, hand):
    hand.click(1050, 60)
    win.front = DIALOG
    hand.text("x")
    assert hand.users_window() is None  # she typed where the user is: what changes there may well be hers


def test_ctrl_stays_down_for_her_clicks_and_not_for_the_user(win, hand):
    up = hand.hold("ctrl")
    hand.click(1050, 60)
    down = win.of(0x0201)[0]
    assert down[2] & 8 and 0x11 in down[3]  # the message says it, and so does the app's own look at the keyboard
    assert not win.state  # nothing of it is left between two inputs
    hand.scroll(120, 1050, 60)
    assert win.of(w.WM_MOUSEWHEEL)[0][2] & 8
    with pytest.raises(NotOwn):
        hand.click(2050, 60)  # a finger has no Ctrl
    up()
    hand.click(1050, 60)
    assert not win.of(0x0201)[-1][2] & 8


def test_double_esc_lets_go_of_what_she_holds(hand):
    from alice.safety.killswitch import held_tracker

    hand.hold("shift")
    held_tracker.release_all()
    assert hand.held_now() == []


@pytest.mark.parametrize("step, own_mouse", [
    ({"do": "click", "points": [[500, 500]], "hold": "ctrl"}, True), ({"do": "drag", "points": [[1, 1], [9, 9]], "hold": "shift"}, True),
    ({"do": "move", "by": [0, 100]}, False), ({"do": "click", "here": True}, False), ({"do": "wait", "hold": "w"}, False),
    ({"do": "move", "points": [[1, 1]], "hold": "right_button"}, False), ({"do": "click", "points": [[1, 1]], "button": "back"}, False),
])
def test_which_calls_are_for_the_real_mouse_as_a_whole(monkeypatch, step, own_mouse):
    from alice.reflex.close_up import Region
    from alice.tools import computer, hands

    monkeypatch.setattr(computer, "unknown_keys", lambda names: [])  # asks pyautogui, which wants a screen
    plan = hands.read_plan([step], Region(0, 0, 1000, 1000))
    assert (hands.needs_the_real_mouse(plan) == "") is own_mouse


def test_a_call_for_the_real_mouse_is_refused_in_background_mode(monkeypatch):
    ctx = NS(state={own.STATE_KEY: object()}, config=NS(data={"drive": {"own_pointer": True}}))
    monkeypatch.setattr(own.sys, "platform", "win32")
    monkeypatch.setattr(policy, "current_mode", lambda c: "background")
    with pytest.raises(policy.ModeRefusalError), own.real_only(ctx, "it has to be the real one"):
        pass
    monkeypatch.setattr(policy, "current_mode", lambda c: "drive")
    assert own.hand_for(ctx) is not None
    with own.real_only(ctx, "it has to be the real one"):
        assert own.hand_for(ctx) is None
    assert own.hand_for(ctx) is not None


def test_turned_off_her_pointer_is_forgotten(monkeypatch):
    monkeypatch.setattr(own.sys, "platform", "win32")
    monkeypatch.setattr(own, "_last", NS(at=(5, 5), users_window=lambda: (0, 0, 9, 9)))
    assert own.place() == (5, 5)
    assert own.hand_for(NS(state={}, config=NS(data={"drive": {"own_pointer": False}}))) is None and own.place() is None and own.users_window() is None


def test_nothing_goes_over_a_thing_first_when_the_mouse_is_her_own(monkeypatch):
    """Lying over a thing takes the user's pointer, so an ordinary click of hers must not begin with it."""
    from alice.tools import hands

    ctx = NS(state={own.STATE_KEY: object()}, config=NS(data={"drive": {"own_pointer": True}}))
    monkeypatch.setattr(policy, "current_mode", lambda c: "drive")
    monkeypatch.setattr("alice.modes.step_confirm.active", lambda c: False)
    monkeypatch.setattr(own.sys, "platform", "win32")
    assert not hands.drives(ctx)
    with own.real_only(ctx, "a step for the real one"):
        assert hands.drives(ctx)


# ------------------------------------------------------------------ a field that UI Automation gives the keyboard to
class _Field:
    """A text field. UI Automation's own SetFocus and SetValue bring its window to the front (`loud`)."""

    CurrentControlType, CurrentIsKeyboardFocusable, CurrentIsReadOnly = 50004, True, False

    def __init__(self, legacy: bool = True, takes: bool = True) -> None:
        self.legacy, self.takes, self.loud, self.CurrentValue, self.CurrentHasKeyboardFocus = legacy, takes, 0, "", False

    def SetFocus(self) -> None: self.loud, self.CurrentHasKeyboardFocus = self.loud + 1, True

    def SetValue(self, text: str) -> None: self.loud, self.CurrentValue = self.loud + 1, text
    def RangeFromPoint(self, at: Any) -> Any: return NS(MoveEndpointByRange=lambda *_a: None, Select=lambda: setattr(self, "cursor", (at.x, at.y)))


@pytest.mark.parametrize("legacy, takes, loud", [(True, True, 0), (True, False, 1), (False, True, 1)])
def test_a_field_gets_the_keyboard_and_its_text_without_coming_to_the_front(monkeypatch, legacy, takes, loud):
    from alice.modes.background import win32
    from alice.modes.own import elements

    el, awake = _Field(legacy, takes), []

    class Quiet:
        def Select(self, flag: int) -> None:
            assert flag == elements.TAKE_FOCUS and awake
            el.CurrentHasKeyboardFocus = el.takes

        def SetValue(self, text: str) -> None:
            if el.takes:
                el.CurrentValue = text

    def pattern(_el: Any) -> Quiet:
        if not el.legacy:
            raise OSError("no such pattern")
        return Quiet()

    monkeypatch.setattr(elements, "TAKES", 0.02)
    monkeypatch.setattr(elements, "_chain", lambda *_a, **_k: [el])
    monkeypatch.setattr(elements, "_pattern", lambda _el, _name: el)
    monkeypatch.setattr(win32, "_legacy", pattern)
    monkeypatch.setitem(elements._written, "at", None)
    took = elements.focus(5, 6, lambda: awake.append(1))
    assert took is (None if loud else True) and el.CurrentHasKeyboardFocus and el.loud == loud
    assert getattr(el, "cursor", None) == (None if loud else (5, 6))
    wrote = [elements.write((5, 5), part) for part in ("ış", "ık")]
    assert all(wrote) and el.CurrentValue == "ışık" and el.loud == 3 * loud


@pytest.mark.parametrize("took, finger", [(True, False), (None, True), (False, True)])
def test_a_click_on_a_wpf_field_wakes_its_window_only_for_itself(win, hand, took, finger):
    # An app may take half a second for its first finger, and comes to the front after it: none where the cursor can be put there
    hand.elements.offers = False
    hand.elements.focus = lambda x, y, wake: wake() or took
    woken: list[int] = []
    win.activate = woken.append
    hand.click(3500, 100)
    assert woken == [WPF] and win.front == USER and bool(win.fingers) is finger


def test_text_goes_where_the_keys_have_led_and_not_back_to_the_field_that_was_clicked(win, hand):
    # Tab went to the next field and the text into the first; after Ctrl+A it was added instead of taking the place of the old
    written: list[str] = []
    hand.elements.write = lambda at, text: written.append(text) or True
    hand.click(3500, 100)
    hand.text("name")
    hand.keys(["tab"], [0x09])
    hand.text("no")
    assert written == ["name"] and [chr(m[2]) for m in win.sent if m[1] == w.WM_CHAR] == ["n", "o"]
    hand.click(3500, 200)
    hand.text("again")
    assert written == ["name", "again"]


def test_a_key_waits_until_the_app_is_done_with_her_finger(win):
    now, slept = [100.0], []
    h = Hand(win, clock=lambda: now[0], sleep=slept.append, elements=Elements(), show=lambda x, y: None)
    h.elements.offers, h.window = False, WPF
    h._window_since, h._front_then, h._lifted = 100.0, USER, 99.9
    h.keys(["ctrl", "a"], [0x11, 0x41])
    assert max(slept) == pytest.approx(0.2)
    now[0] += 1
    slept.clear()
    h.keys(["tab"], [0x09])
    assert max(slept) < 0.1


# ---------------------------------------------------------------------- an app that is too busy to look


class Busy:
    """user32 with a window that answers only the n-th time it is asked."""

    def __init__(self, answers_at: int, there: bool = True) -> None:
        self.asked, self.answers_at, self.there = 0, answers_at, there

    def IsWindow(self, _h: int) -> bool:  # noqa: N802
        return self.there

    def SendMessageTimeoutW(self, *_a: Any) -> int:  # noqa: N802
        self.asked += 1
        return int(self.asked >= self.answers_at)


def asked(user32: Busy, patience: float) -> bool:
    api = object.__new__(w.Win32)
    api.u = user32
    return api.caught_up(1, patience)


def test_a_busy_window_is_waited_for_until_it_has_looked():
    busy = Busy(answers_at=9)
    assert asked(busy, 5.0) and busy.asked == 10  # two answers, after eight times none


def test_the_wait_ends_with_its_patience_or_the_window():
    assert not asked(Busy(answers_at=10**9), 0.02)
    gone = Busy(answers_at=10**9, there=False)  # Ctrl+W closed it
    assert not asked(gone, 60.0) and gone.asked == 0


def test_ctrl_stays_down_longer_for_a_busy_app_than_a_wait_between_letters(win, hand):
    from alice.modes.own.hand import HELD_FOR

    hand.click(1050, 60)
    win.patience.clear()
    hand.keys(["ctrl", "t"], [0x11, 0x54])
    assert win.patience == [HELD_FOR]


# ------------------------------------------------------------------------------------------------- menu bars and title bars
def test_a_menu_bar_is_opened_and_gets_no_message(win, hand):
    """The message for a place in the app said nothing to Windows' own menu bar: it stayed shut, and she clicked again and again."""
    win.front, win.frame = win.root(PAINT), True
    hand.click(1200, 300)
    assert hand.elements.pressed == [(1200, 300)] and not win.sent


def test_the_window_comes_to_the_front_for_its_menu_and_the_users_is_given_back(win, hand):
    win.front, win.frame = USER, True
    hand.click(1200, 300)
    assert hand.elements.pressed
    for t in threading.enumerate():
        if t.name == "alice-menu":
            t.join(5)
    assert win.front == USER


def test_a_title_bar_that_offers_nothing_is_for_the_real_pointer(win, hand):
    win.front, win.frame, hand.elements.offers = USER, True, False
    with pytest.raises(NotOwn):
        hand.click(1200, 300)
    with pytest.raises(NotOwn):
        hand.mouse_down(1200, 300)
    assert win.front == USER and not win.sent


def test_in_background_mode_a_menu_bar_does_not_come_to_the_front(win, hand):
    win.front, win.frame, hand.borrow = USER, True, None
    with pytest.raises(NotOwn):
        hand.click(1200, 300)
    assert win.front == USER and not hand.elements.pressed
