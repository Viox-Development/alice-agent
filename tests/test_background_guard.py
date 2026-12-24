"""Focus-preservation invariant and Drive handoff (issue #1372), on FixtureApp through the Windows executor's fakes."""

from __future__ import annotations

from pathlib import Path

from alice.modes.background import FOCUS_STOLEN, OK, REQUIRES_DRIVE
from alice.modes.background import guard as g
from alice.modes.background import win32
from alice.tools.base import ToolContext
from tests.test_background_win32 import APP_WINDOW, USER_WINDOW, Button, FakeWin32, Field, _result
from tests.fixtures.fixture_app import FixtureApp


def _guarded(cache=None, notify=None):
    app = FixtureApp()
    api = FakeWin32(app)
    ex = win32.WinBackgroundExecutor(api, win32.bind(api, APP_WINDOW))
    cards: list = []
    guard = g.FocusInvariantGuard(
        ex,
        "fixture.exe",
        "FixtureApp",
        lambda: (api.fg, api.pos),
        cache or g.SessionCapabilityCache(),
        give_back=lambda before: api.set_foreground(before[0]),
        notify=notify or cards.append,
    )
    return app, api, guard, cards


def test_a_step_that_activates_the_app_stops_background_and_offers_the_handoff():
    app, api, guard, cards = _guarded()
    assert guard.step("set_text", Field(app), "kedi", read_back=lambda: app.query).status == OK
    r = guard.step("invoke", Button(app, api, activates=True), read_back=lambda: _result(app))
    assert r.status == FOCUS_STOLEN and r.done is True
    assert api.fg == USER_WINDOW  # given back
    assert guard.halted and guard.cache.requires_drive("fixture.exe")
    assert cards and cards[0]["options"] == ["Switch to Drive", "Guide me", "Cancel"]
    assert "FixtureApp" in cards[0]["recap"]
    # no further Background step on that app
    before = list(app.events)
    assert guard.step("set_text", Field(app), "again").status == REQUIRES_DRIVE
    assert app.events == before
    assert guard.detected_in is not None and guard.detected_in <= g.DETECT_BUDGET


def test_the_guard_catches_a_change_the_executor_did_not_report():
    app, api, _, _ = _guarded()

    class Blind:  # an executor that reports ok whatever happens
        def invoke(self, element, read_back=None):
            api.fg = APP_WINDOW
            api.pos = (1, 1)
            return win32.BackgroundResult(OK, "uia:Invoke")

    cards: list = []
    guard = g.FocusInvariantGuard(
        Blind(),
        "x.exe",
        "X",
        lambda: (api.fg, api.pos),
        g.SessionCapabilityCache(),
        give_back=lambda before: setattr(api, "fg", before[0]),
        notify=cards.append,
    )
    r = guard.step("invoke", object())
    assert r.status == FOCUS_STOLEN and "foreground" in r.detail and "pointer" in r.detail
    assert api.fg == USER_WINDOW and len(cards) == 1


def test_the_session_cache_carries_over_to_the_next_task_on_the_same_app():
    ctx = ToolContext(cwd=Path("."), config=None)  # type: ignore[arg-type]
    cache = g.cache_for(ctx)
    assert g.cache_for(ctx) is cache
    app, api, guard, _ = _guarded(cache=cache)
    guard.step("invoke", Button(app, api, activates=True))
    app2, _, guard2, cards2 = _guarded(cache=g.cache_for(ctx))
    r = guard2.step("set_text", Field(app2), "x")
    assert r.status == REQUIRES_DRIVE and "took the focus" in r.detail
    assert app2.query == "" and cards2 == []  # no second card: the first already asked


def test_other_apps_are_not_affected():
    cache = g.SessionCapabilityCache()
    cache.mark("other.exe", g.REQUIRES, "x")
    app, _, guard, _ = _guarded(cache=cache)
    assert guard.step("set_text", Field(app), "kedi", read_back=lambda: app.query).status == OK


def test_card_is_translated_and_non_blocking(monkeypatch):
    from alice import i18n

    monkeypatch.setattr(i18n, "_", lambda s: {"Switch to Drive": "Drive moduna geç"}.get(s, s))
    card = g.handoff_card("Notepad", "the foreground window changed")
    assert card["kind"] == "next_step" and card["options"][0] == "Drive moduna geç"
    assert "Notepad" in card["recap"] and "foreground" in card["recap"]
