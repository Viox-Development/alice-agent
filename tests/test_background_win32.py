"""Windows Background executor (issue #1370), against FixtureApp through a fake Win32 layer: no real window or input."""

from __future__ import annotations

import threading
from types import SimpleNamespace as NS
from typing import Any

from alice.modes.background import FOCUS_STOLEN, OK, REQUIRES_DRIVE, TARGET_GONE, UNSUPPORTED
from alice.modes.background import base, win32
from tests.fixtures.fixture_app import RESULT_LABEL, SEARCH_BUTTON, SEARCH_FIELD, FixtureApp

USER_WINDOW, APP_WINDOW, FIELD_WINDOW, OTHER_WINDOW = 100, 200, 201, 300
APP_PID, OTHER_PID = 4242, 777


class FakeWin32:
    """Windows of two processes: the user's (foreground, typing) and FixtureApp's (in the background)."""

    def __init__(self, app: FixtureApp, drops_messages: bool = False):
        self.app = app
        self.drops_messages = drops_messages  # like Win11 Notepad: PostMessageW succeeds, nothing happens
        self.fg = USER_WINDOW
        self.pos: tuple[int, int] = (640, 360)
        self.windows = {USER_WINDOW: OTHER_PID, APP_WINDOW: APP_PID, FIELD_WINDOW: APP_PID, OTHER_WINDOW: OTHER_PID}
        self.started = {APP_PID: 1000.0, OTHER_PID: 50.0}
        self.posted: list[tuple[int, int, int, int]] = []

    def foreground(self) -> int:
        return self.fg

    def cursor(self) -> tuple[int, int]:
        return self.pos

    def window_pid(self, hwnd: int) -> int:
        if hwnd not in self.windows:
            raise OSError(f"no window {hwnd}")
        return self.windows[hwnd]

    def process_started(self, pid: int) -> float:
        return self.started[pid]

    def post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        self.posted.append((hwnd, msg, wparam, lparam))
        if not self.drops_messages and hwnd == FIELD_WINDOW and msg == win32.WM_CHAR:
            self.app.set_text(SEARCH_FIELD, self.app.query + chr(wparam))
        if not self.drops_messages and hwnd == APP_WINDOW and msg == win32.WM_MOUSEWHEEL:
            self.app.scroll(down=(wparam >> 16) >= 0x8000)
        return True

    def set_foreground(self, hwnd: int) -> bool:
        self.fg = hwnd
        return True


class Field:
    """FixtureApp's search field as a UIA element with the Value pattern."""

    def __init__(self, app: FixtureApp, pid: int = APP_PID):
        self.app, self.pid = app, pid

    def set_value(self, text: str) -> None:
        self.app.set_text(SEARCH_FIELD, text)


class Button:
    def __init__(self, app: FixtureApp, api: FakeWin32 | None = None, activates: bool = False):
        self.app, self.api, self.activates = app, api, activates
        self.pid = APP_PID

    def invoke(self) -> None:
        if self.activates and self.api is not None:
            self.api.fg = APP_WINDOW  # the pattern brought the app to the front (Freefall #747)
        self.app.click(SEARCH_BUTTON)


class Stubborn:
    """A field that comes to the front and takes no text."""

    pid = APP_PID

    def __init__(self, api: FakeWin32):
        self.api = api

    def set_value(self, text: str) -> None:
        self.api.fg = APP_WINDOW


class FieldWindow:
    """A field with no Value pattern: characters can only go as WM_CHAR to its own window."""

    handle = FIELD_WINDOW
    pid = APP_PID


def _setup(**kw: Any) -> tuple[FixtureApp, FakeWin32, win32.WinBackgroundExecutor]:
    app = FixtureApp()
    api = FakeWin32(app, **kw)
    return app, api, win32.WinBackgroundExecutor(api, win32.bind(api, APP_WINDOW))


def _result(app: FixtureApp) -> str:
    return next(e["name"] for e in app.elements() if e["id"] == RESULT_LABEL)


def test_set_text_and_invoke_update_the_app_without_touching_the_user():
    app, api, ex = _setup()
    r1 = ex.set_text(Field(app), "kedi", read_back=lambda: app.query)
    r2 = ex.invoke(Button(app), read_back=lambda: _result(app))
    assert (r1.status, r1.how) == (OK, "msaa:Value")
    assert (r2.status, r2.how) == (OK, "msaa:DefaultAction")
    assert _result(app) == "Results for 'kedi'"
    assert api.fg == USER_WINDOW and api.pos == (640, 360)


def test_a_classic_button_gets_a_posted_press_and_one_that_does_not_answer_is_not_waited_for(monkeypatch):
    app, api, ex = _setup()
    raw = NS(GetCurrentPropertyValue=lambda p: p in (30031, 30090), CurrentIsEnabled=True, CurrentControlType=50000,
             CurrentClassName="WindowsForms10.BUTTON.app.0.27e58b9_r8_ad1")
    info = NS(handle=FIELD_WINDOW, process_id=APP_PID, element=raw)
    assert ex.invoke(win32.UiaElement(NS(element_info=info), api)).how == "msaa:DefaultAction"
    assert api.posted == [(FIELD_WINDOW, win32.BM_CLICK, 0, 0)]  # its dialog may stay open: the post has come back

    let_go = threading.Event()
    acc = NS(CurrentDefaultAction="Press", DoDefaultAction=let_go.wait)
    monkeypatch.setattr(win32, "_legacy", lambda raw: acc)
    monkeypatch.setattr(win32, "ANSWERS", 0.05)
    info.handle = 0
    r = ex.invoke(win32.UiaElement(NS(element_info=info), api))
    let_go.set()
    assert (r.status, r.done) == (OK, None) and "may have opened a dialog" in r.detail

    def not_enabled() -> None:
        e = OSError("COMError")
        e.hresult = win32.NOT_ENABLED  # type: ignore[attr-defined]
        raise e

    acc.DoDefaultAction = not_enabled  # what Chromium says for a page that is covered completely
    r = ex.invoke(win32.UiaElement(NS(element_info=info), api))
    assert (r.status, r.done) == (UNSUPPORTED, False) and "other windows cover all of it" in r.detail


def test_a_window_that_comes_to_the_front_a_moment_later_is_seen_too(monkeypatch):
    app, api, ex = _setup()
    # A busy machine fires the 20 ms timer later than the 0.1 s the executor watches. The watch ends at the change,
    # so a long one costs nothing here.
    monkeypatch.setattr(base, "WATCH", 5.0)

    class Late(Button):
        def invoke(self) -> None:
            super().invoke()
            threading.Timer(0.02, lambda: setattr(api, "fg", APP_WINDOW)).start()

    r = ex.invoke(Late(app))
    assert (r.status, r.done) == (FOCUS_STOLEN, None) and api.fg == USER_WINDOW


def test_wm_char_reaches_the_targets_own_window():
    app, api, ex = _setup()
    r = ex.set_text(FieldWindow(), "abc", read_back=lambda: app.query)
    assert (r.status, r.how) == (OK, "message:WM_CHAR")
    assert app.query == "abc"
    assert {p[0] for p in api.posted} == {FIELD_WINDOW}


def test_a_target_that_drops_messages_is_background_unsupported():
    app, api, ex = _setup(drops_messages=True)
    r = ex.set_text(FieldWindow(), "abc", read_back=lambda: app.query)
    assert r.status == UNSUPPORTED and not r.ok
    assert app.query == ""


def test_a_pattern_that_activates_the_window_is_focus_stolen_and_focus_goes_back():
    app, api, ex = _setup()
    r = ex.invoke(Button(app, api, activates=True), read_back=lambda: _result(app))
    assert r.status == FOCUS_STOLEN and r.done is True  # it took effect all the same (#1832)
    assert api.fg == USER_WINDOW
    assert ex.invoke(Button(app, api, activates=True)).done is None  # nothing to read back: it can't be told
    app.query = "the same"
    assert ex.set_text(Stubborn(api), "x", read_back=lambda: app.query).done is False


def test_an_action_that_ran_into_a_timeout_may_have_been_done():
    app, api, ex = _setup()

    class Busy(Button):  # a click that opens a dialog: the call comes back only when that is closed
        def invoke(self) -> None:
            app.click(SEARCH_BUTTON)
            e = OSError("timed out")
            e.hresult = -2146233083  # type: ignore[attr-defined]
            raise e

    app.query = "kedi"
    r = ex.invoke(Busy(app), read_back=lambda: _result(app))
    assert (r.status, r.done) == (OK, True)
    r = ex.invoke(Busy(app), read_back=lambda: "nothing new")
    assert (r.status, r.done) == (OK, None) and "timed out" in r.detail


def test_a_change_that_shows_a_moment_later_counts():
    app, _api, ex = _setup()
    seen: list[int] = []
    r = ex.invoke(Button(app), read_back=lambda: seen.append(1) or len(seen) > 3)
    assert (r.status, r.done) == (OK, True)


def test_the_accessible_object_is_used_and_not_the_patterns_that_raise(monkeypatch):
    done: list[Any] = []
    acc = NS(CurrentDefaultAction="Press", DoDefaultAction=lambda: done.append("default"), Select=lambda f: done.append(f))
    monkeypatch.setattr(win32, "_legacy", lambda raw: acc)

    def el(kind: int, *has: int) -> win32.UiaElement:
        raw = NS(GetCurrentPropertyValue=lambda p: p in has, CurrentIsEnabled=True, CurrentControlType=kind)
        return win32.UiaElement(NS(element_info=NS(handle=0, process_id=APP_PID, element=raw)))

    line, radio, box = el(50007, 30036, 30090), el(50013, 30036, 30090), el(50002, 30041, 30090)
    assert line.patterns == {"select"} and box.patterns == {"toggle"}
    line.select(), radio.select(), box.toggle()
    assert done == [2, "default", "default"]
    assert el(50024, 30041, 30028, 30090).patterns == set()  # a line of a tree with a box: its default action opens it
    assert el(50000, 30031).patterns == set()  # no accessible object: only the pattern that raises is left


def test_modifier_shortcuts_need_drive_mode():
    _, api, ex = _setup()
    for keys in ("ctrl+s", "Alt+Tab", "win+d", "Ctrl-Shift-T"):
        assert ex.keys(keys).status == REQUIRES_DRIVE
    assert api.posted == []
    assert win32.has_modifier("ctrl+s") and not win32.has_modifier("enter")


def test_messages_never_go_to_another_process():
    app, api, ex = _setup()
    assert ex.click(OTHER_WINDOW, 10, 10).status == UNSUPPORTED
    assert ex.scroll(USER_WINDOW, -3).status == UNSUPPORTED
    assert ex.set_text(Field(app, pid=OTHER_PID), "x").status == UNSUPPORTED
    assert api.posted == []


def test_a_reused_pid_or_a_closed_window_is_target_gone():
    app, api, ex = _setup()
    api.started[APP_PID] = 2000.0  # the pid now belongs to a new process
    assert ex.set_text(Field(app), "x").status == TARGET_GONE
    api.started[APP_PID] = 1000.0
    del api.windows[APP_WINDOW]
    assert ex.invoke(Button(app)).status == TARGET_GONE
    assert app.query == ""


def test_click_and_scroll_are_scoped_messages_with_read_back():
    app, api, ex = _setup()
    r = ex.scroll(APP_WINDOW, -3, read_back=lambda: app.offset)
    assert (r.status, r.how) == (OK, "message:wheel")
    assert app.offset > 0
    hwnd, msg, wparam, _ = api.posted[-1]
    assert (hwnd, msg, wparam >> 16) == (APP_WINDOW, win32.WM_MOUSEWHEEL, (-360) & 0xFFFF)
    # FixtureApp's window ignores the click message: no change, never a false ok
    assert ex.click(APP_WINDOW, 5, 5, read_back=lambda: _result(app)).status == UNSUPPORTED
    assert api.fg == USER_WINDOW and api.pos == (640, 360)


def test_an_element_without_patterns_is_unsupported():
    app, api, ex = _setup()

    class Listed:
        pid = APP_PID
        patterns: set[str] = set()

        def invoke(self) -> None:  # present on the wrapper, but the element has no Invoke pattern
            raise AssertionError("must not be called")

    assert ex.invoke(Listed()).status == UNSUPPORTED
    assert ex.set_text(object(), "x").status == UNSUPPORTED


def test_check_focus_preserved_names_what_moved():
    assert win32.check_focus_preserved((1, (0, 0)), (1, (0, 0))) == ""
    assert "foreground" in win32.check_focus_preserved((1, (0, 0)), (2, (0, 0)))
    assert "pointer" in win32.check_focus_preserved((1, (0, 0)), (1, (3, 0)))
