"""alice/app/window.py: the desktop window remembers its size, position and maximized state (#576).

No real window opens: pywebview is a fake module, and screens are plain objects with x, y, width and height."""

from __future__ import annotations

import json
import sys
import types
from types import SimpleNamespace

import pytest

from alice.app import window
from alice.config import alice_home

PRIMARY = SimpleNamespace(x=0, y=0, width=1920, height=1080)
RIGHT = SimpleNamespace(x=1920, y=0, width=2560, height=1440)


def _write(data):
    path = window.window_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


DEFAULT = {"width": 1320, "height": 880, "x": None, "y": None, "maximized": False, "zoom": 1.0}


# --------------------------------------------------------------------- load
def test_the_file_lives_in_the_alice_home():
    assert window.window_state_path() == alice_home() / "app-window.json"


def test_no_file_gives_the_defaults():
    assert window.load_window_state([PRIMARY]) == DEFAULT


@pytest.mark.parametrize("text", ["", "{not json", "[1, 2]", "null", '"1320x880"'])
def test_a_broken_file_gives_the_defaults(text):
    _write(text)
    assert window.load_window_state([PRIMARY]) == DEFAULT


def test_valid_values_are_used():
    _write({"width": 1500, "height": 900, "x": 2200, "y": 100, "maximized": True})
    assert window.load_window_state([PRIMARY, RIGHT]) == {"width": 1500, "height": 900, "x": 2200, "y": 100,
                                                          "maximized": True, "zoom": 1.0}


def test_a_size_below_the_minimum_is_raised_to_it():
    _write({"width": 300, "height": 200})
    got = window.load_window_state([PRIMARY])
    assert (got["width"], got["height"]) == window.WINDOW_MIN


@pytest.mark.parametrize("data", [
    {"width": "1500", "height": 900}, {"width": 1500}, {"width": True, "height": 900},
    {"width": 0, "height": 900}, {"width": -5, "height": 900}, {"width": 99999, "height": 900},
    {"width": float("nan"), "height": 900},
])
def test_a_bad_size_keeps_the_default_size(data):
    _write(json.dumps(data, allow_nan=True))
    got = window.load_window_state([PRIMARY])
    assert (got["width"], got["height"]) == window.WINDOW_SIZE


def test_a_float_size_from_a_scaled_display_is_rounded_down():
    _write({"width": 1400.7, "height": 900.2})
    got = window.load_window_state([PRIMARY])
    assert (got["width"], got["height"]) == (1400, 900)


def test_a_position_on_an_unplugged_monitor_is_dropped():
    _write({"width": 1500, "height": 900, "x": 2200, "y": 100})
    got = window.load_window_state([PRIMARY])  # the right-hand monitor is gone
    assert (got["x"], got["y"]) == (None, None)
    assert (got["width"], got["height"]) == (1500, 900)


@pytest.mark.parametrize("x, y, kept", [
    (100, 100, True),
    (-1300, 50, True),     # mostly off the left edge, but 120 px of the title bar still show
    (-1400, 50, False),    # only 20 px left on screen: too little to grab
    (1850, 50, False),     # 70 px on the primary, the rest where no monitor is
    (100, -10, False),     # title bar above the top of the screen
    (100, 1050, False),    # title bar below the bottom
    (-32000, -32000, False),  # where Windows parks a minimized window
])
def test_the_title_bar_must_be_reachable(x, y, kept):
    _write({"width": 1420, "height": 900, "x": x, "y": y})
    got = window.load_window_state([PRIMARY])
    assert (got["x"] is not None) is kept


def test_the_position_is_dropped_when_the_screens_are_unknown():
    _write({"width": 1500, "height": 900, "x": 100, "y": 100})
    assert window.load_window_state([])["x"] is None
    assert window.load_window_state(None)["x"] is None


def test_screens_with_missing_attributes_are_skipped():
    _write({"width": 1500, "height": 900, "x": 100, "y": 100})
    broken = [SimpleNamespace(width=1920, height=1080), SimpleNamespace(x=0, y=0, width=0, height=1080)]
    assert window.load_window_state(broken)["x"] is None
    assert window.load_window_state([*broken, PRIMARY])["x"] == 100


def test_only_a_true_maximized_counts():
    _write({"maximized": "yes"})
    assert window.load_window_state([PRIMARY])["maximized"] is False


# --------------------------------------------------------------------- save
def test_save_and_load_round_trip():
    state = {"width": 1600, "height": 1000, "x": 40, "y": 30, "maximized": False, "zoom": 1.2, "other": "dropped"}
    assert window.save_window_state(state) is True
    saved = json.loads(window.window_state_path().read_text(encoding="utf-8"))
    assert saved == {"width": 1600, "height": 1000, "x": 40, "y": 30, "maximized": False, "zoom": 1.2}
    assert window.load_window_state([PRIMARY]) == {"width": 1600, "height": 1000, "x": 40, "y": 30, "maximized": False,
                                                   "zoom": 1.2}
    assert not window.window_state_path().with_suffix(".tmp").exists()


def test_save_reports_a_folder_it_cannot_write(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert window.save_window_state(DEFAULT, path=blocker / "app-window.json") is False


# ------------------------------------------------------------------ tracker
class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_tracker_follows_normal_moves_and_resizes():
    t = window.WindowTracker(dict(DEFAULT), clock=Clock())
    t.resized(1500, 950)
    t.moved(200, 120)
    assert t.state == {"width": 1500, "height": 950, "x": 200, "y": 120, "maximized": False, "zoom": 1.0}


def test_tracker_keeps_the_normal_size_while_maximized():
    clock = Clock()
    t = window.WindowTracker(dict(DEFAULT), clock=clock)
    t.resized(1500, 950)
    t.moved(200, 120)
    clock.now += 5
    # The backend reports the full-screen size and corner just before "maximized".
    t.resized(1920, 1040)
    t.moved(0, 0)
    t.maximized()
    t.resized(1920, 1040)  # and again while maximized
    assert t.state == {"width": 1500, "height": 950, "x": 200, "y": 120, "maximized": True, "zoom": 1.0}
    t.restored()
    assert t.state["maximized"] is False
    t.resized(1400, 900)
    assert t.state["width"] == 1400


def test_tracker_only_undoes_changes_right_before_maximizing():
    clock = Clock()
    t = window.WindowTracker(dict(DEFAULT), clock=clock)
    t.resized(1500, 950)
    clock.now += 5
    t.maximized()
    assert (t.state["width"], t.state["height"]) == (1500, 950)


def test_tracker_ignores_the_minimized_window():
    t = window.WindowTracker({**DEFAULT, "x": 50, "y": 60}, clock=Clock())
    t.minimized_()
    t.moved(-32000, -32000)
    t.moved(10, 10)
    t.resized(160, 28)
    assert (t.state["x"], t.state["y"], t.state["width"]) == (50, 60, 1320)
    t.restored()  # back from the taskbar: still not maximized
    assert t.state["maximized"] is False and not t.minimized
    t.moved(-32000, -32000)  # parked coordinates are never saved
    assert t.state["x"] == 50


def test_a_maximized_window_back_from_the_taskbar_says_so():
    """Windows sends "maximized" then and no "restored": the page stayed at its low memory level."""
    told = []
    t = window.WindowTracker({**DEFAULT, "maximized": True}, clock=Clock(), on_minimized=told.append)
    t.minimized_()
    t.maximized()
    assert told == [True, False] and not t.minimized


def test_restoring_a_maximized_window_from_the_taskbar_keeps_it_maximized():
    t = window.WindowTracker({**DEFAULT, "maximized": True}, clock=Clock())
    t.minimized_()
    t.restored()
    assert t.state["maximized"] is True


def test_tracker_ignores_events_without_numbers():
    t = window.WindowTracker(dict(DEFAULT), clock=Clock())
    t.resized()
    t.moved()
    t.resized("wide", 900)
    assert t.state == DEFAULT


class Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class BrokenEvent:
    def __iadd__(self, handler):
        return NotImplemented  # so "+=" raises TypeError, as an event that refuses handlers would


def test_attach_subscribes_to_the_events_that_exist():
    events = SimpleNamespace(resized=Event(), moved=Event(), maximized=BrokenEvent(), restored=Event())
    t = window.WindowTracker(dict(DEFAULT))
    t.attach(SimpleNamespace(events=events))  # no "minimized" event, and one that refuses handlers
    assert events.resized.handlers == [t.resized] and events.moved.handlers == [t.moved]
    assert events.restored.handlers == [t.restored]
    t.attach(SimpleNamespace())  # an old pywebview without window.events


# ------------------------------------------------------------- open_window
class FakeWin:
    def __init__(self):
        self.events = SimpleNamespace(resized=Event(), moved=Event(), maximized=Event(), minimized=Event(),
                                      restored=Event())

    def load_url(self, url):
        pass

    def destroy(self):
        pass


def _fake_webview(monkeypatch, screens, during_start=None, start_error=None):
    seen = {}
    win = FakeWin()

    def create_window(title, url, **kw):
        seen["kw"] = kw
        return win

    def start(**kw):
        if during_start:
            during_start(win)
        if start_error:
            raise start_error

    mod = types.SimpleNamespace(create_window=create_window, start=start)
    if screens is not None:
        mod.screens = screens
    monkeypatch.setitem(sys.modules, "webview", mod)
    return seen


def test_open_window_uses_the_saved_place_and_saves_the_new_one(monkeypatch):
    _write({"width": 1500, "height": 900, "x": 2200, "y": 100, "maximized": True})

    def user(win):
        win.events.restored.handlers[0]()
        win.events.resized.handlers[0](1700, 1000)
        win.events.moved.handlers[0](2300, 150)

    seen = _fake_webview(monkeypatch, [PRIMARY, RIGHT], during_start=user)
    assert window.open_window("http://127.0.0.1:9000/", quiet=False) == "webview"
    kw = seen["kw"]
    assert (kw["width"], kw["height"], kw["x"], kw["y"], kw["maximized"]) == (1500, 900, 2200, 100, True)
    assert kw["min_size"] == window.WINDOW_MIN and kw["minimized"] is False
    saved = json.loads(window.window_state_path().read_text(encoding="utf-8"))
    assert saved == {"width": 1700, "height": 1000, "x": 2300, "y": 150, "maximized": False, "zoom": 1.0}


def test_open_window_centres_a_window_whose_monitor_is_gone(monkeypatch):
    _write({"width": 1500, "height": 900, "x": 2200, "y": 100})
    seen = _fake_webview(monkeypatch, [PRIMARY])
    window.open_window("http://127.0.0.1:9000/", quiet=False)
    assert "x" not in seen["kw"] and "y" not in seen["kw"] and "maximized" not in seen["kw"]
    assert (seen["kw"]["width"], seen["kw"]["height"]) == (1500, 900)


def test_open_window_in_game_mode_stays_minimized_and_remembers_maximized(monkeypatch):
    _write({"width": 1500, "height": 900, "maximized": True})
    seen = _fake_webview(monkeypatch, None)  # this backend lists no screens
    window.open_window("http://127.0.0.1:9000/", quiet=True)
    assert seen["kw"]["minimized"] is True and "maximized" not in seen["kw"]
    assert json.loads(window.window_state_path().read_text(encoding="utf-8"))["maximized"] is True


def test_open_window_saves_even_when_the_window_loop_fails(monkeypatch):
    def user(win):
        win.events.resized.handlers[0](1600, 990)

    _fake_webview(monkeypatch, [PRIMARY], during_start=user, start_error=RuntimeError("GUI crashed"))
    with pytest.raises(RuntimeError):
        window.open_window("http://127.0.0.1:9000/", quiet=False)
    assert json.loads(window.window_state_path().read_text(encoding="utf-8"))["width"] == 1600


def test_open_window_when_listing_screens_fails(monkeypatch):
    class Mod:
        @property
        def screens(self):
            raise RuntimeError("no display before start")

    assert window._screens(Mod()) == []  # noqa: SLF001


def test_minimizing_tells_the_window_to_give_back_memory():
    from alice.app.window import WindowTracker

    seen = []
    t = WindowTracker({"width": 1, "height": 1, "x": None, "y": None, "maximized": False}, on_minimized=seen.append)
    t.minimized_()
    t.restored()
    t.restored()  # un-maximizing is not a restore from the taskbar
    assert seen == [True, False]


def test_a_failing_memory_hint_never_breaks_the_window():
    from alice.app.window import WindowTracker

    def boom(_):
        raise RuntimeError("no WebView2")

    t = WindowTracker({"width": 1, "height": 1, "x": None, "y": None, "maximized": False}, on_minimized=boom)
    t.minimized_()
    assert t.minimized


def test_the_page_zooms_its_window_and_the_choice_is_remembered(monkeypatch):
    """#1609: Ctrl + changed a number and nothing on the screen. The window answers by calling the page: a return value
    never arrives on macOS."""
    _write({"width": 1500, "height": 900, "zoom": 1.2})
    asked, told = [], []

    def user(win):
        win.run_js = told.append
        for factor in (0, 1.3, 9, "x", 1.5):
            assert seen["kw"]["js_api"].zoom(factor) is None

    monkeypatch.setattr(window, "page_zoom", lambda win, z: asked.append(z) or True)
    seen = _fake_webview(monkeypatch, [PRIMARY], during_start=user)
    window.open_window("http://127.0.0.1:9000/", quiet=False)
    assert asked == [1.2, 1.3, 2.0, 1.0, 1.5]
    assert told[:2] == ["zoomIs(1.2, false)", "zoomIs(1.3, true)"]  # the first: what the last launch had
    assert json.loads(window.window_state_path().read_text(encoding="utf-8"))["zoom"] == 1.5


def test_a_window_that_cannot_zoom_says_so(monkeypatch):
    import types

    told = []
    page = window.WindowPage({"zoom": 1.0})
    page.zoom(1.2)  # no window yet
    page._window = types.SimpleNamespace(evaluate_js=told.append)  # an older pywebview
    monkeypatch.setattr(window.sys, "platform", "linux")
    page.zoom(1.2)
    monkeypatch.setattr(window, "page_zoom", lambda win, z: 1 / 0)
    page.zoom(1.2)
    assert told == ["zoomIs(0, true)"] * 2 and page._state["zoom"] == 1.0


@pytest.mark.parametrize("bad", [None, True, "2", 0, -1, float("nan"), float("inf")])
def test_a_broken_saved_zoom_is_one(bad):
    assert window.clean_zoom(bad) == 1.0


def test_webview2_and_webkit_scale_the_page(monkeypatch):
    import types

    did = []
    monkeypatch.setitem(sys.modules, "System", types.SimpleNamespace(Action=lambda f: f))
    wv = type("WebView2", (), {"ZoomFactor": 1.0, "BeginInvoke": lambda self, f: f()})()
    win = types.SimpleNamespace(native=types.SimpleNamespace(browser=types.SimpleNamespace(webview=wv)), uid="master")
    monkeypatch.setattr(window.sys, "platform", "win32")
    assert window.page_zoom(win, 1.3) and wv.ZoomFactor == 1.3
    assert not window.page_zoom(object(), 1.3)
    view = types.SimpleNamespace(respondsToSelector_=lambda s: s == "setPageZoom:", setPageZoom_=did.append)
    helper = types.SimpleNamespace(callAfter=lambda f, *a: f(*a))
    monkeypatch.setitem(sys.modules, "PyObjCTools", types.SimpleNamespace(AppHelper=helper))
    cocoa = types.SimpleNamespace(BrowserView=types.SimpleNamespace(instances={"master": types.SimpleNamespace(webview=view)}))
    for name, mod in (("webview", types.ModuleType("webview")), ("webview.platforms", types.ModuleType("p")), ("webview.platforms.cocoa", cocoa)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(window.sys, "platform", "darwin")
    assert window.page_zoom(win, 1.4) and did == [1.4]
    assert not window.page_zoom(types.SimpleNamespace(uid="gone"), 1.4)
