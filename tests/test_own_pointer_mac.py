"""ALICE's own hand on macOS (alice/modes/own/mac.py, #1827), over a fake of the calls to the system: a Cocoa window behind the
user's takes keys posted to its process and accessibility presses, and no click."""

from __future__ import annotations

import sys

import pytest

from alice.modes import own
from alice.modes.own import NotOwn, mac
from alice.modes.own.mac import CMD, CTRL, FN, SHIFT, MacHand, Thing, Window
from alice.modes.own.mac_events import DOWN, DRAGGED, MOVED, UP, activity, key_window
from alice.tools.base import ToolError

MINE, USERS = Window(7, 70, "Notes", (0, 0, 400, 300), "Notes"), Window(8, 80, "Mail", (500, 0, 900, 300), "Mail")


class Real:
    """The real events of mac_events.py. An app takes them while it takes itself for the active one; a left press brings its window up."""

    def __init__(self, api):
        self.api, self.active, self.log, self.works, self.opens = api, set(), [], True, False

    def tell(self, pid, window, active):
        self.log.append(("active" if active else "inactive", window))
        if active and self.works:
            self.active.add(pid)
        else:
            self.active.discard(pid)
        return True

    def mouse(self, pid, window, kind, at, inside, button=0, clicks=0, flags=0):
        assert pid in self.active
        self.log.append((kind, *inside, clicks, flags))
        if kind == DOWN[0]:
            if (thing := self.api.things.get(at)) is not None and thing.role == "AXTextField":
                self.api.focus(thing)
            self.api.windows.sort(key=lambda w: w.number != window)
        if kind == UP[0] and self.opens:
            self.api.menus = 2

    def key(self, pid, window, code, flags, down):
        assert pid in self.active
        self.log.append(("key", window, code, flags, down))

    def wheel(self, pid, window, at, inside, up, right, flags=0):
        assert pid in self.active
        self.log.append(("wheel", *inside, up, right))


class Fake:
    def __init__(self):
        self.events, self.menus, self.lifted, self.clicked = None, 0, [], False
        self.windows = [USERS, MINE]
        self.at, self.sent, self.pressed, self.brought = (600, 100), [], [], []
        self.things = {}
        self.has_caret = None
        self.takes_caret, self.accepts, self.comes_up = True, True, False
        self.parents = {}
        self.holds, self.woken = [], None

    def real(self):
        return self.events

    def user_pressed(self, seconds):
        return self.clicked

    def is_active(self, pid):
        return pid in self.events.active

    def menu(self, pid):
        return self.menus > 0

    def over(self, window):
        return self.windows[:self.windows.index(window)]

    def lift(self, window):
        self.lifted.append(window.number)
        self.windows.remove(window)
        self.windows.insert(0, window)

    def cursor(self):
        return self.at

    def corners(self):
        return [(0, 0), (999, 0), (0, 799), (999, 799)]

    def active(self):
        return self.windows[0] if self.windows else None

    def active_pid(self):
        return self.windows[0].pid if self.windows else 0

    def activate(self, pid):
        self.brought.append(pid)
        self.windows.sort(key=lambda w: w.pid != pid)

    def alive(self, pid):
        return any(w.pid == pid for w in self.windows)

    def window(self, number):
        return next((w for w in self.windows if w.number == number), None)

    def window_at(self, x, y):
        return next((w for w in self.windows if w.rect[0] <= x < w.rect[2] and w.rect[1] <= y < w.rect[3]), None)

    def thing_at(self, pid, x, y):
        return self.things.get((x, y))

    def parent(self, thing):
        return self.parents.get(thing.ref)

    def caret(self, pid):
        return self.has_caret

    def value(self, thing):
        return self.holds.pop(0) if self.holds else None

    def wake(self, pid, on=True):
        self.woken = on

    def focus(self, thing):
        if self.takes_caret:
            self.has_caret = thing

    def focused(self, thing):
        return self.has_caret is thing

    def press(self, thing):
        self.pressed.append(thing.ref)
        if self.comes_up:
            self.windows.sort(key=lambda w: w.pid != MINE.pid)
        return self.accepts

    def key(self, pid, code, flags, down, char):
        self.sent.append((pid, code, flags, down, char))
        if code == mac.KEYS["escape"] and down:
            self.menus -= 1

    def text(self, pid, char):
        self.sent.append((pid, char))


@pytest.fixture
def world():
    api, now = Fake(), [0.0]
    api.things = {(20, 20): Thing("words", "AXStaticText"), (30, 30): Thing("field", "AXTextField", name="To"), (40, 40): Thing("canvas", "AXGroup")}
    api.parents = {"words": Thing("button", "AXButton", actions=frozenset({"AXPress"})), "canvas": Thing("win", "AXWindow", actions=frozenset({"AXPress"}))}
    hand = MacHand(api, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s), show=lambda x, y: None)
    return api, hand, now


def test_a_click_presses_the_button_whose_words_lie_there_and_the_users_app_stays(world):
    api, hand, _ = world
    hand.click(20, 20)
    assert api.pressed == ["button"] and api.active() is USERS and not api.brought and api.at == (600, 100)
    assert hand.keyboard_window() == 7 and hand.types_elsewhere() and hand.users_window() == USERS.rect and hand.window_now() == (7, 7)


def test_a_canvas_is_not_pressed_at_another_place_than_the_point(world):
    api, hand, now = world
    press = frozenset({"AXPress", "AXShowMenu"})
    api.things |= {(200, 200): Thing("drawing", "AXImage", actions=press, rect=(150, 150, 280, 280)), (60, 60): Thing("icon", "AXImage", actions=press, rect=(50, 50, 82, 82)),
                   (290, 290): Thing("photo", "AXImage", rect=(150, 150, 300, 300))}
    api.parents |= {"drawing": Thing("block", "AXGroup", actions=press), "block": Thing("page", "AXWebArea"), "photo": Thing("link", "AXLink", actions=press)}
    with pytest.raises(NotOwn, match="as a whole"):
        hand.click(200, 200)
    assert not api.pressed and now[0] < 0.1
    hand.click(60, 60)
    hand.click(290, 290)
    assert api.pressed == ["icon", "link"]


def test_an_app_that_comes_to_the_front_goes_back(world):
    api, hand, _ = world
    api.comes_up = True
    hand.click(20, 20)
    assert api.brought == [80] and api.active() is USERS
    api.clicked = True  # the user went there themselves
    hand.click(20, 20)
    assert api.brought == [80]


def test_text_goes_to_the_field_that_was_clicked_and_not_to_the_users_app(world):
    api, hand, _ = world
    hand.click(30, 30)
    hand.text("ığ🙂\n")
    assert not api.pressed and [s[0] for s in api.sent] == [70] * 5
    assert [s[1] for s in api.sent] == ["ı", "ğ", "🙂", mac.KEYS["enter"], mac.KEYS["enter"]]


def test_a_password_field_is_known(world):
    api, hand, _ = world
    hand.click(30, 30)
    assert hand.field() == ("To", "")
    api.has_caret = Thing("pw", "AXTextField", "AXSecureTextField", "Password")
    assert hand.field() == ("Password", "password")


def test_chromiums_answer_about_the_last_point_presses_nothing_and_it_is_asked_again(world):
    api, hand, _ = world
    old = Thing("delete", "AXButton", actions=frozenset({"AXPress"}), rect=(200, 200, 260, 220))
    new = Thing("export", "AXButton", actions=frozenset({"AXPress"}), rect=(40, 40, 90, 60))
    answers = [old, None, new]
    api.thing_at = lambda pid, x, y: answers.pop(0)
    hand.click(50, 50)
    assert api.pressed == ["export"]
    api.thing_at = lambda pid, x, y: old
    with pytest.raises(NotOwn):
        hand.click(50, 50)
    assert api.pressed == ["export"]


def test_an_emoji_the_app_dropped_is_said(world):
    api, hand, _ = world
    hand.click(30, 30)
    api.holds = [""] + ["hi "] * 60
    with pytest.raises(ToolError, match="no 🙂"):
        hand.text("hi 🙂")
    api.holds = ["", "hi ", "hi 🙂"]
    hand.text("hi 🙂")
    api.holds = []  # it doesn't say what it holds
    hand.text("hi 🙂")


def test_a_field_that_holds_what_it_held_is_said_and_a_line_that_was_sent_is_not(world):
    api, hand, _ = world
    hand.click(30, 30)
    api.holds = ["old"] * 60
    with pytest.raises(ToolError, match="held before"):
        hand.text("new")
    api.holds = ["", ""]
    hand.text("sent\n")


def test_a_page_of_safari_doesnt_tell_the_caret_so_it_is_the_field_she_clicked(world):
    api, hand, _ = world
    hand.click(30, 30)
    here = api.has_caret
    api.caret = lambda pid: None
    api.focused = lambda thing: thing is here
    hand.text("x")
    assert api.sent == [(70, "x")]
    api.focused = lambda thing: False  # she has gone on with Tab
    with pytest.raises(ToolError, match="caret"):
        hand.text("y")
    api.focused = lambda thing: None  # no answer isn't a no
    hand.text("z")
    assert api.sent[-1] == (70, "z")


def test_firefox_names_its_window_so_it_is_the_field_she_clicked_until_tab(world):
    api, hand, _ = world
    page = Thing("page", "AXGroup", "AXUnknown", "Mail", rect=(0, 0, 400, 300))  # as Firefox 161 does
    api.things |= {(30, 30): Thing("field", "AXTextField", name="To", rect=(20, 20, 200, 40)),
                   (50, 50): Thing("secret", "AXTextField", "AXSecureTextField", "Password", rect=(20, 45, 200, 65))}
    api.caret, api.focused = lambda pid: page, lambda thing: False
    hand.click(30, 30)
    hand.text("x")
    assert api.sent == [(70, "x")] and hand.field() == ("To", "")
    hand.click(50, 50)
    assert hand.field() == ("Password", "password")
    hand.keys(["tab"], [1])
    with pytest.raises(ToolError, match="caret"):  # where to, nobody says
        hand.text("y")
    for other in (Thing("other", "AXTextField", rect=(0, 0, 400, 300)), Thing("list", "AXList", rect=(210, 0, 400, 300)), Thing("list", "AXList")):
        api.caret = lambda pid, other=other: other  # something else has it: the click didn't move it
        with pytest.raises(NotOwn, match="take the caret"):
            hand.click(30, 30)
    api.caret = lambda pid: Thing("page", "AXWebArea")
    hand.click(30, 30)


@pytest.mark.parametrize("wakes", [True, False])
def test_chromium_is_asked_for_all_of_its_accessibility_before_it_presses(world, wakes):
    api, hand, _ = world
    api.thing_at = lambda pid, x, y: Thing("link", "AXLink", actions=frozenset({"AXPress"} if api.woken and wakes else ()))
    if wakes:
        hand.click(50, 50)
        assert api.pressed == ["link"] and api.woken
    else:
        with pytest.raises(NotOwn, match="no way to press"):
            hand.click(50, 50)
        assert not api.pressed  # it would have said that all went well
    hand.leave()
    assert api.woken is False


def test_nothing_is_typed_without_a_caret_or_a_window(world):
    api, hand, _ = world
    hand.click(20, 20)
    with pytest.raises(ToolError, match="caret"):
        hand.text("x")
    api.windows = []
    with pytest.raises(ToolError, match="no window"):
        hand.text("x")
    assert not api.sent


@pytest.fixture
def real(world):
    api = world[0]
    api.events = Real(api)
    return api.events


def test_a_double_click_is_real_and_the_users_window_is_on_top_again(world, real):
    api, hand, _ = world
    between = Window(9, 90, "Music", (100, 100, 700, 500), "Music")
    api.windows.insert(1, between)
    hand.click(20, 30, clicks=2)
    assert real.log == [("active", 7), (MOVED, 20, 30, 0, 0), (DOWN[0], 20, 30, 1, 0), (UP[0], 20, 30, 1, 0), (DOWN[0], 20, 30, 2, 0), (UP[0], 20, 30, 2, 0), ("inactive", 7)]
    assert api.windows == [USERS, between, MINE] and api.lifted == [9, 8] * 2 and api.at == (600, 100) and not api.brought
    assert hand.keyboard_window() == 7


def test_what_accessibility_cannot_press_is_clicked_for_real_and_a_button_is_not(world, real):
    api, hand, _ = world
    hand.click(20, 20)
    assert api.pressed == ["button"] and not real.log
    hand.click(40, 40)
    assert (DOWN[0], 40, 40, 1, 0) in real.log and api.active() is USERS
    hand.text("k\n")  # nobody says what has the caret there: the app is active while she types
    assert api.sent == [(70, "k"), (70, 36, 0, True, ""), (70, 36, 0, False, "")] and real.log[-2:] == [("active", 7), ("inactive", 7)]
    hand.click(40, 40)
    api.has_caret, api.holds = Thing("field", "AXTextField", rect=(20, 200, 60, 220)), ["old"] * 60
    hand.text("k")  # Safari still names the field from before
    api.has_caret, api.holds = None, []
    hand.click(20, 20)
    with pytest.raises(ToolError, match="caret"):
        hand.text("k")


def test_a_press_an_app_answers_with_an_error_is_not_done_a_second_time(world, real):
    api, hand, _ = world
    api.accepts = False
    with pytest.raises(NotOwn, match="refused"):
        hand.click(20, 20)
    assert not real.log


def test_a_menu_that_takes_the_users_keyboard_is_closed_and_said(world, real):
    api, hand, _ = world
    with pytest.raises(NotOwn, match="right click"):
        hand.click(20, 20, "right")
    assert not real.log
    real.opens = True
    with pytest.raises(NotOwn, match="menu"):
        hand.click(40, 40)
    assert api.menus == 0 and [s[1] for s in api.sent] == [mac.KEYS["escape"]] * 4 and not real.active
    assert real.log[-2:] == [("inactive", 7)] * 2  # once before the menu goes
    api.parents["words"] = Thing("list", "AXPopUpButton", actions=frozenset({"AXPress"}))
    api.menus = 1
    with pytest.raises(NotOwn, match="menu"):
        hand.click(20, 20)
    assert api.pressed == ["list"] and api.menus == 0


def test_a_field_is_clicked_for_real_and_her_text_goes_there_and_never_to_the_user(world, real):
    api, hand, _ = world
    lift = api.lift
    api.lift = lambda w: None  # the user's window comes back on top a moment later than she goes on
    hand.click(30, 30)
    lift(USERS)
    assert (DOWN[0], 30, 30, 1, 0) in real.log and hand.keyboard_window() == 7 and hand.field() == ("To", "")
    hand.click(20, 30, clicks=2)
    lift(USERS)
    assert hand.keyboard_window() == 7
    api.has_caret = api.things[30, 30]
    hand.text("a")
    assert api.sent == [(70, "a")]
    api.takes_caret, api.has_caret = False, None
    with pytest.raises(NotOwn, match="take the caret"):
        hand.click(30, 30)
    api.takes_caret, real.works = True, False  # no real click here: through accessibility
    hand.click(30, 30)
    assert api.has_caret is api.things[30, 30]


def test_a_stroke_is_one_press_and_ends_when_it_is_cut_off(world, real):
    api, hand, _ = world
    hand.mouse_down(30, 40)
    assert api.active() is USERS and real.active == {70}
    hand.move(50, 60)
    hand.free()
    assert [e for e in real.log if e[0] in (*DOWN, *DRAGGED, *UP)] == [(DOWN[0], 30, 40, 1, 0), (DRAGGED[0], 50, 60, 1, 0), (UP[0], 50, 60, 1, 0)]
    assert not real.active and hand._down is None
    hand.mouse_up()


def test_the_wheel_hovering_and_held_keys(world, real):
    api, hand, _ = world
    hand.scroll(-2, 20, 20)
    hand.scroll(1, sideways=True, x=20, y=20)
    hand.hovers(30, 30)
    up = hand.hold("shift")
    hand.click(20, 20)
    up()
    assert [e for e in real.log if e[0] == "wheel"] == [("wheel", 20, 20, -3, 0)] * 2 + [("wheel", 20, 20, 0, 3)]
    assert (MOVED, 30, 30, 0, 0) in real.log and (DOWN[0], 20, 20, 1, SHIFT) in real.log and not api.pressed


def test_command_goes_to_an_app_that_takes_itself_for_the_active_one(world, real):
    api, hand, _ = world
    hand.click(30, 30)
    hand.keys(["command", "a"], [1, 1])
    assert not api.sent and real.log[-4:] == [("active", 7), ("key", 7, 0, CMD, True), ("key", 7, 0, CMD, False), ("inactive", 7)]


def test_a_macos_on_which_the_app_doesnt_take_itself_for_active_gets_no_click(world, real):
    api, hand, now = world
    real.works = False
    for do in (lambda: hand.click(20, 20, clicks=2), lambda: hand.mouse_down(20, 20), lambda: hand.scroll(-1, 20, 20)):
        with pytest.raises(NotOwn, match="didn't take"):
            do()
    assert {e[0] for e in real.log} == {"active", "inactive"} and hand._down is None


def test_in_the_app_the_user_is_in_there_are_no_real_events(world, real):
    api, hand, _ = world
    api.windows.append(Window(10, 80, "Second letter", (0, 400, 400, 700), "Mail"))
    with pytest.raises(NotOwn, match="the user is in 'Mail'"):
        hand.click(20, 420, clicks=2)
    with pytest.raises(NotOwn, match="nothing at that point"):
        hand.click(20, 420)
    assert not real.log


def test_an_app_the_user_goes_to_meanwhile_stays_active(world, real):
    api, hand, _ = world
    hand.mouse_down(30, 40)
    api.windows = [MINE, USERS]
    api.lift = lambda w: None
    hand.mouse_up()
    assert real.active == {70}


def test_a_system_without_the_calls_has_no_real_events(monkeypatch):
    from alice.modes.own import mac_events

    def gone(path):
        raise OSError(path)

    mac_events.there.cache_clear()
    monkeypatch.setattr(mac_events.ctypes, "CDLL", gone)
    assert not mac_events.there()
    mac_events.there.cache_clear()
    monkeypatch.setattr(mac_events.ctypes, "CDLL", lambda path: object())  # the framework is there, the call isn't
    assert not mac_events.there()
    mac_events.there.cache_clear()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS' own calls")
def test_this_macos_has_the_calls():
    from alice.modes.own import mac_events

    assert mac_events.there()


def test_the_records_have_the_layout_the_window_server_uses():
    on, off = activity(0x01020304, True), activity(0x01020304, False)
    assert len(on) == on[4] == 0xF8 and on[8] == 0x0D and on[0x3C:0x40] == bytes([4, 3, 2, 1]) and (on[0x8A], off[0x8A]) == (1, 2)
    first, second = key_window(5, 1), key_window(5, 2)
    assert (first[8], second[8]) == (1, 2) and first[0x3A] == 0x10 and first[0x20:0x30] == b"\xff" * 16 and len(first) == 0xF8


@pytest.mark.parametrize("do, why", [
    (lambda h: h.click(20, 20, clicks=2), "double"), (lambda h: h.click(20, 20, "right"), "right"), (lambda h: h.click(20, 20, "middle"), "middle"),
    (lambda h: h.click(40, 40), "nothing at that point"), (lambda h: h.click(450, 20), "no window"),
    (lambda h: h.scroll(-3, 20, 20), "wheel"), (lambda h: h.mouse_down(20, 20), "drag"), (lambda h: h.hovers(20, 20), "hovering"),
    (lambda h: h.keys(["command", "a"], [1, 1]), "own mouse and keyboard"), (lambda h: h.keys(["command", "tab"], [1, 1]), "macOS' own"), (lambda h: h.keys(["a", "b"], [1, 1]), "one key"),
    (lambda h: h.keys(["ctrl", "left"], [1, 1]), "Spaces"), (lambda h: h.keys(["ctrl", "ş"], [1, 1]), "has no"),
])
def test_without_real_events_what_needs_them_is_refused_before_anything_is_sent(world, do, why):
    api, hand, _ = world
    hand.window, hand._window_since, hand._front_then = 7, hand.clock(), 8
    with pytest.raises(NotOwn, match=why):
        do(hand)
    assert not api.pressed and not api.sent and not api.brought


def test_a_press_that_is_refused_and_a_field_that_takes_no_caret_are_said(world):
    api, hand, _ = world
    api.accepts = api.takes_caret = False
    for at in ((20, 20), (30, 30)):
        with pytest.raises(NotOwn):
            hand.click(*at)
    assert hand.window == 0


def test_keys_go_down_and_up_with_their_modifiers(world):
    api, hand, _ = world
    hand.click(30, 30)
    hand.keys(["shift", "left"], [1, 1])
    hand.keys(["ctrl", "e"], [1, 1])
    hand.keys(["shift", "a"], [1, 1])
    up = hand.hold("shift")
    hand.keys(["end"], [1])
    with pytest.raises(NotOwn, match="shift"):
        hand.click(20, 20)
    up()
    hand.keys(["tab"], [1])
    assert api.sent == [(70, 123, SHIFT | FN, True, ""), (70, 123, SHIFT | FN, False, ""), (70, 14, CTRL, True, "e"), (70, 14, CTRL, False, "e"), (70, "A"),
                        (70, 119, SHIFT | FN, True, ""), (70, 119, SHIFT | FN, False, ""), (70, 48, 0, True, ""), (70, 48, 0, False, "")]


def test_a_key_is_let_go_when_the_wait_is_cut_off(world):
    api, hand, _ = world
    hand.click(30, 30)
    with pytest.raises(KeyboardInterrupt):
        hand.keys(["down"], [1], 5.0, lambda s: (_ for _ in ()).throw(KeyboardInterrupt))
    assert [s[3] for s in api.sent] == [True, False]


def test_her_keyboard_goes_to_the_users_window_when_they_changed_it_or_after_a_while(world):
    api, hand, now = world
    hand.click(20, 20)
    third = Window(9, 90, "Music", (0, 400, 100, 500), "Music")
    api.windows.insert(0, third)
    assert hand.keyboard_window() == 9
    api.windows.remove(third)
    now[0] += 100
    assert hand.keyboard_window() == 8 and not hand.types_elsewhere()


def test_the_pointer_in_a_corner_stops_her(world, monkeypatch):
    from alice.tools import computer

    class Stop(Exception):
        pass

    monkeypatch.setattr(computer, "_pyautogui", lambda: type("PG", (), {"FailSafeException": Stop}))
    api, hand, _ = world
    hand.click(20, 20)
    api.at = (0, 0)
    with pytest.raises(Stop):
        hand.click(20, 20)
    assert api.pressed == ["button"]


def test_it_is_chosen_on_a_mac_in_background_mode_only(monkeypatch):
    from types import SimpleNamespace

    from alice.modes import policy

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mac, "MacOS", Fake)
    config = SimpleNamespace(data={})
    assert own.wanted(config) and not own.wanted(SimpleNamespace(data={"drive": {"own_pointer": False}}))
    ctx = SimpleNamespace(config=config, state={})
    for mode, kind in (("drive", None), ("background", MacHand)):
        monkeypatch.setattr(policy, "current_mode", lambda c, m=mode: m)
        hand = own.hand_for(ctx)
        assert (hand is None) if kind is None else isinstance(hand, kind)

    def refuses():
        raise OSError("ALICE needs the Accessibility permission")

    monkeypatch.setattr(mac, "MacOS", refuses)
    assert own.hand_for(SimpleNamespace(config=config, state={})) is None  # as before: Background says it has no mouse here


def test_every_letter_and_name_is_a_key():
    assert set(mac.LETTERS) == set("abcdefghijklmnopqrstuvwxyz") and len(set(mac.LETTERS.values())) == 26
    assert not set(mac.LETTERS.values()) & set(mac.KEYS.values())
    assert MacHand.codes(["a", "enter", "command", "f11", "scrolllock"]) == [1, 1, 1, 1, None]
