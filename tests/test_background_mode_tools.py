"""Background mode at the tool boundary (#1510): enforced, ui_act through the Background executor, no fallback."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import feature_flags
from alice.modes import policy
from alice.modes.background import guard as focus_guard
from alice.modes.background import runtime, win32
from alice.reflex.recovery import FailureKind, classify
from alice.tools import desktop, scoped_lock
from alice.tools.base import ToolContext
from tests.fixtures.fixture_app import SEARCH_BUTTON, SEARCH_FIELD, FixtureApp
from tests.test_background_win32 import APP_PID, APP_WINDOW, USER_WINDOW, FakeWin32

UIA = {30031: "Invoke", 30036: "SelectionItem", 30041: "Toggle", 30043: "Value", 30090: "LegacyIAccessible"}


def _raises(what: str):
    def fn(*_a, **_k):
        raise AssertionError(what)

    return fn


class FakeUia:
    """A pywinauto wrapper of a FixtureApp control. Its own patterns bring the window to the front, as UI Automation does
    (#1832), and the real-input methods fail the test: only its accessible object may be used."""

    def __init__(self, app: FixtureApp, control: str, api: FakeWin32, patterns: set[str], activates: bool = False):
        self.app, self.control, self.api = app, control, api
        self.action = "Press"
        patterns = patterns | {"LegacyIAccessible"}
        avail = {pid for pid, name in UIA.items() if name in patterns}
        self.element_info = SimpleNamespace(
            process_id=APP_PID, handle=0, element=SimpleNamespace(
                GetCurrentPropertyValue=lambda p: p in avail, wrapper=self, CurrentControlType=50000,
                CurrentIsEnabled=True)
        )
        steals = "a pattern that gives the element the keyboard first"
        self.iface_invoke = SimpleNamespace(Invoke=_raises(steals))
        self.iface_toggle = SimpleNamespace(Toggle=_raises(steals))
        self.iface_value = SimpleNamespace(SetValue=_raises(steals), CurrentIsReadOnly=False)
        self.activates = activates

    def acc(self):
        return SimpleNamespace(CurrentDefaultAction=self.action, DoDefaultAction=self._press, SetValue=self._write)

    def _write(self, text):
        if self.activates:
            self.api.fg = APP_WINDOW
        self.app.set_text(self.control, text)

    def _press(self):
        if self.activates:
            self.api.fg = APP_WINDOW
        self.app.click(self.control)

    def get_value(self):
        return self.app.query if self.control == SEARCH_FIELD else ""

    def click_input(self, *a, **k):
        raise AssertionError("the real pointer must not be used in Background mode")

    double_click_input = right_click_input = set_focus = type_keys = click_input


@pytest.fixture
def setup(monkeypatch):
    app = FixtureApp()
    api = FakeWin32(app)
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr(win32, "Win32", lambda: api)
    monkeypatch.setattr(win32, "_legacy", lambda raw: raw.wrapper.acc())
    monkeypatch.setattr("alice.modes.background.runtime.app_of", lambda pid: ("fixture.exe", "FixtureApp"))
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    ctx = ToolContext(cwd=Path("."), config=None)  # type: ignore[arg-type]
    policy.set_mode(ctx, "background")
    button = FakeUia(app, SEARCH_BUTTON, api, {"Invoke"})
    field = FakeUia(app, SEARCH_FIELD, api, {"Value"})
    ctx.state["ui_elems"] = {1: field, 2: button}
    ctx.state["ui_items"] = {
        1: {"id": 1, "role": "Edit", "name": "Search"},
        2: {"id": 2, "role": "Button", "name": "Search"},
    }
    ctx.state["ui_window"] = APP_WINDOW
    with feature_flags.override(background_mode=True):
        yield SimpleNamespace(app=app, api=api, ctx=ctx, button=button)


def test_ui_act_works_in_the_background_without_the_users_focus_or_pointer(setup):
    out = desktop.ui_act(setup.ctx, 1, "set_text", "kedi")
    assert "background, msaa:Value" in out and setup.app.query == "kedi"
    out = desktop.ui_act(setup.ctx, 2, "click")
    assert "background, msaa:DefaultAction" in out and "(unverified)" in out  # a button has no state to read back
    assert setup.app.result == "Results for 'kedi'"
    assert setup.api.fg == USER_WINDOW and setup.api.pos == (640, 360)


def test_actions_that_need_the_real_input_are_refused(setup):
    for action in ("double_click", "right_click", "focus", "type", "expand"):
        with pytest.raises(policy.BackgroundRefusalError) as e:
            desktop.ui_act(setup.ctx, 2, action, "x")
        assert e.value.kind == "background_mode_refusal"
    assert setup.app.events == []


def test_a_field_that_ignores_the_value_is_refused_not_typed_into(setup):
    setup.app.drop_typing = True
    with pytest.raises(policy.BackgroundRefusalError) as e:
        desktop.ui_act(setup.ctx, 1, "set_text", "kedi")
    assert "background_unsupported" in str(e.value)


def test_a_stolen_focus_returns_the_handoff_card_and_stops_background_on_that_app(setup):
    setup.app.query = "kedi"
    setup.ctx.state["ui_elems"][2] = FakeUia(setup.app, SEARCH_BUTTON, setup.api, {"Invoke"}, activates=True)
    res = desktop.UIAct().run(setup.ctx, element_id=2, action="click")
    assert not res.is_error and "focus_stolen" in res.text and "was not done" not in res.text  # it was sent (#1832)
    assert "(unverified) it may have been done" in res.text and "before you have checked" in res.text  # a button has no state
    assert setup.app.result == "Results for 'kedi'"
    assert res.card["options"][0] == "Switch to Drive"
    assert setup.api.fg == USER_WINDOW
    assert focus_guard.cache_for(setup.ctx).requires_drive("fixture.exe")
    with pytest.raises(policy.BackgroundRefusalError, match="requires_drive_mode"):
        desktop.ui_act(setup.ctx, 1, "set_text", "x")


def test_a_step_that_worked_and_took_the_focus_is_told_as_done(setup):
    setup.ctx.state["ui_elems"][1] = FakeUia(setup.app, SEARCH_FIELD, setup.api, {"Value"}, activates=True)
    res = desktop.UIAct().run(setup.ctx, element_id=1, action="set_text", text="kedi")
    assert setup.app.query == "kedi" and setup.api.fg == USER_WINDOW
    assert "done, but the window came to the front" in res.text and "Don't repeat this step" in res.text
    assert not res.is_error and "was not done" not in res.text and "unverified" not in res.text
    assert res.card["options"][0] == "Switch to Drive" and runtime.HANDOFF_KEY not in setup.ctx.state


def test_a_step_that_did_nothing_and_took_the_focus_was_not_done(setup):
    setup.app.drop_typing = True
    setup.ctx.state["ui_elems"][1] = FakeUia(setup.app, SEARCH_FIELD, setup.api, {"Value"}, activates=True)
    res = desktop.UIAct().run(setup.ctx, element_id=1, action="set_text", text="kedi")
    assert res.is_error and "was not done: focus_stolen" in res.text and res.card


def test_an_element_that_offers_nothing_quiet_is_refused_before_it_is_touched(setup):
    setup.button.action = ""  # no default action
    with pytest.raises(policy.BackgroundRefusalError, match="without bringing its window to the front"):
        desktop.ui_act(setup.ctx, 2, "click")
    setup.button.action = "Press"
    setup.button.element_info.element.CurrentIsEnabled = False  # a browser's page that is covered completely says so too
    with pytest.raises(policy.BackgroundRefusalError, match="other windows cover all of it"):
        desktop.ui_act(setup.ctx, 2, "click")
    setup.ctx.state["ui_elems"][1].iface_value.CurrentIsReadOnly = True
    with pytest.raises(policy.BackgroundRefusalError, match="read-only"):
        desktop.ui_act(setup.ctx, 1, "set_text", "x")
    assert setup.app.events == [] and setup.api.fg == USER_WINDOW


def test_a_button_that_only_tells_that_it_is_enabled_cannot_show_that_the_click_did_nothing(setup, monkeypatch):
    monkeypatch.setattr(FakeUia, "is_enabled", lambda self: True, raising=False)  # as every pywinauto wrapper
    setup.app.query = "kedi"
    out = desktop.ui_act(setup.ctx, 2, "click")
    assert "(unverified)" in out and "before you repeat it" in out and setup.app.result == "Results for 'kedi'"


def test_selecting_what_is_selected_already_is_no_failure(setup, monkeypatch):
    el = FakeUia(setup.app, SEARCH_BUTTON, setup.api, {"SelectionItem"})
    el.iface_selection_item = SimpleNamespace(CurrentIsSelected=True)
    setup.ctx.state["ui_elems"][2] = el
    assert "it is selected already" in desktop.ui_act(setup.ctx, 2, "select") and setup.app.events == []
    monkeypatch.setattr(FakeUia, "acc", lambda self: SimpleNamespace(Select=lambda how: setattr(el.iface_selection_item, "CurrentIsSelected", True)))
    el.iface_selection_item.CurrentIsSelected = False
    out = desktop.ui_act(setup.ctx, 2, "select")
    assert "msaa:Select" in out and "unverified" not in out  # it shows itself that it is selected


def test_turned_off_background_mode_refuses_every_acting_step(setup):
    with feature_flags.override(background_mode=False):
        with pytest.raises(policy.BackgroundRefusalError, match="turned off"):
            desktop.ui_act(setup.ctx, 2, "click")
    assert setup.app.events == []


def test_another_window_than_the_list_was_read_from_is_refused(setup):
    setup.ctx.state["ui_window"] = USER_WINDOW
    with pytest.raises(policy.BackgroundRefusalError, match="read it again"):
        desktop.ui_act(setup.ctx, 2, "click")


def test_ui_act_holds_only_the_target_app(setup):
    assert desktop.UIAct().desktop_keys(setup.ctx, {"element_id": 2}) == (scoped_lock.app_target(APP_PID),)
    policy.set_mode(setup.ctx, "drive")
    assert desktop.UIAct().desktop_keys(setup.ctx, {"element_id": 2}) == scoped_lock.EVERYTHING


@pytest.mark.parametrize(
    "tool,verb", [("computer", "click"), ("computer", "type"), ("computer_task", "run"), ("reflex", "click")]
)
def test_foreground_tools_are_refused_and_never_retried(tool, verb):
    ctx = ToolContext(cwd=Path("."), config=None)  # type: ignore[arg-type]
    policy.set_mode(ctx, "background")
    with pytest.raises(policy.BackgroundRefusalError) as e:
        policy.guard(ctx, tool, verb)
    assert classify(e.value, None) == FailureKind.MODE_REFUSED  # the recovery ladder stops at once (#1364)
    policy.guard(ctx, "computer", "screenshot")  # looking is fine
    policy.guard(ctx, "ui_act", "click")  # ui_act goes through the Background executor


def test_other_platforms_refuse_with_the_reason(setup, monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    with pytest.raises(policy.BackgroundRefusalError, match="macOS"):
        desktop.ui_act(setup.ctx, 2, "click")
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    with pytest.raises(policy.BackgroundRefusalError, match="Wayland"):
        desktop.ui_act(setup.ctx, 2, "click")
