"""ALICE Live (#1538): the bar's mode, state, window and page."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import feature_flags
from alice.app import live
from alice.modes import drive
from alice.modes.policy import MODES, current_mode

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, ev):
        self.events.append(ev)


def fake_state(cfg_data=None):
    """The app as the bar sees it: the chat in front, and Live's own chat (#1546), made when first asked for."""
    cfg = SimpleNamespace(data=cfg_data or {})
    st = SimpleNamespace(cfg=cfg, ctx=SimpleNamespace(state={}, config=cfg), agent=SimpleNamespace(busy=False),
                         _queued=False, bus=Bus(), live=None)

    def live_chat():
        if st.live is None:
            st.live = SimpleNamespace(ctx=SimpleNamespace(state={}, config=cfg), busy=False,
                                      agent=SimpleNamespace(busy=False), ui=SimpleNamespace(activity={}))
        return st.live

    st.live_chat = live_chat
    return st


def test_the_bar_offers_exactly_the_execution_modes():
    assert set(live.LIVE_MODES) == set(MODES)


def test_hotkey_defaults_and_follows_config():
    assert live.hotkey(SimpleNamespace(data={})) == "<ctrl>+<alt>+<space>"
    assert live.hotkey(SimpleNamespace(data={"live": {"hotkey": "<ctrl>+<shift>+l"}})) == "<ctrl>+<shift>+l"
    assert live.hotkey(None) == live.DEFAULT_HOTKEY


def test_state_reports_mode_and_what_may_be_chosen():
    st = fake_state()
    with feature_flags.override(background_mode=False):
        snap = live.live_state(st)
    assert snap["mode"] == "drive" and snap["allowed"]["guide"] and snap["allowed"]["dry_run"]
    assert snap["allowed"]["background"] is False
    assert snap["busy"] is False and snap["taken"] is False


@pytest.mark.parametrize("mode", ["guide", "dry_run", "dry-run"])
def test_switching_mode_sets_lives_own_chat_and_tells_every_screen(mode):
    st = fake_state()
    snap = live.set_live_mode(st, mode)
    assert current_mode(st.live.ctx) == mode.replace("-", "_") == snap["mode"]
    assert current_mode(st.ctx) == "drive"  # the chat in front keeps its own mode (#1546)
    assert st.bus.events[-1]["type"] == "live" and st.bus.events[-1]["mode"] == snap["mode"]


def test_background_is_refused_until_it_is_turned_on():
    st = fake_state()
    with feature_flags.override(background_mode=False):
        with pytest.raises(live.LiveModeError) as e:
            live.set_live_mode(st, "background")
    assert e.value.reason == "background_off" and current_mode(st.live_chat().ctx) == "drive"
    with feature_flags.override(background_mode=True):
        assert live.set_live_mode(st, "background")["mode"] == "background"


def test_drive_is_refused_when_turned_off_in_settings():
    st = fake_state({"drive": {"allow_drive_mode": False}})
    live.set_live_mode(st, "guide")
    with pytest.raises(live.LiveModeError) as e:
        live.set_live_mode(st, "drive")
    assert e.value.reason == "drive_off" and current_mode(st.live.ctx) == "guide"


def test_unknown_mode_is_refused():
    with pytest.raises(live.LiveModeError):
        live.set_live_mode(fake_state(), "turbo")


def test_a_takeover_shows_in_the_state():
    mon = drive.monitor
    mon.reset()
    try:
        mon.taken_at, mon.why = 1.0, "the mouse moved"
        snap = live.live_state(fake_state())
        assert snap["taken"] is True and snap["why"] == "the mouse moved"
    finally:
        mon.reset()


def test_window_sits_bottom_centre_and_never_off_screen():
    x, y = live.window_position(1920, 1080)
    assert x == (1920 - live.WIDTH) // 2 and y == 1080 - live.BOTTOM_GAP - live.BAR_H
    assert live.window_position(300, 50) == (0, 0)


def test_window_runs_python_with_the_module():
    assert live.window_command(python="py") == ["py", "-m", "alice.app.live"]


def test_the_bars_process_gets_its_address_through_a_pipe_and_not_on_its_command_line(monkeypatch, tmp_path):
    """Any program of the user can read another one's command line, and the address has the server's key in it."""
    import subprocess

    url, got, made = "http://127.0.0.1:1/live?t=made-up-key&talk=1", tmp_path / "got", []
    monkeypatch.setattr(live, "has_webview", lambda: True)
    monkeypatch.setitem(live._bar, "window", None)
    monkeypatch.setitem(live._bar, "seen", 0.0)
    code = ("import sys, pathlib; from alice.app import live; "
            "live.window_main = lambda url: pathlib.Path(sys.argv[1]).write_text(url) and 0; sys.exit(live.main([]))")
    real = subprocess.Popen

    def popen(cmd, **kw):
        assert not any("made-up-key" in part for part in cmd)
        made.append(real([sys.executable, "-c", code, str(got)], **kw))
        return made[-1]

    monkeypatch.setattr(live.subprocess, "Popen", popen)
    live.launch(url)
    assert made[0].wait(60) == 0 and got.read_text() == url


def test_a_core_from_before_an_update_still_opens_the_bar(monkeypatch):
    asked = []
    monkeypatch.setattr(live, "window_main", lambda url: asked.append(url) or 0)
    assert live.main(["http://127.0.0.1:1/live?t=x"]) == 0 and asked == ["http://127.0.0.1:1/live?t=x"]


def test_window_main_refuses_anything_but_the_local_server():
    assert live.window_main("https://example.com/live") == 2


def test_region_rects_are_clipped_and_malformed_ones_dropped():
    rects = live.region_rects([[8, 300, 624, 56, 28], [-5, -5, 50, 50, 99], "x", [1, 2, 3], [0, 0, "a", 1, 1],
                               [600, 0, 100, 10, 4]], 640, 372)
    assert rects[0] == (8, 300, 624, 56, 28)
    assert rects[1] == (0, 0, 50, 50, 25)  # radius no more than half the side
    assert rects[2] == (600, 0, 40, 10, 4)  # cut at the window's edge
    assert len(rects) == 3
    assert live.region_rects("nope", 640, 72) == []


class FakeWindow:
    """pywebview's window: resize() keeps the edges it is given where they are."""

    def __init__(self):
        self.x, self.y, self.calls, self.height = 640, 936, [], live.BAR_H

    def resize(self, w, h, fix):
        self.calls.append((w, h, fix))
        self.y, self.height = self.y + self.height - h, h


@pytest.fixture
def edges(monkeypatch):
    from types import ModuleType

    fake = ModuleType("webview.window")
    fake.FixPoint = SimpleNamespace(NORTH=1, WEST=2, EAST=4, SOUTH=8)
    monkeypatch.setitem(sys.modules, "webview", ModuleType("webview"))
    monkeypatch.setitem(sys.modules, "webview.window", fake)


def test_fit_grows_the_window_upwards_in_one_step_and_keeps_the_bar_in_place(edges):
    """Resized and then moved, the bar jumped each time, and at 125 % it climbed up the screen."""
    api = live.WindowApi((1920, 1080))
    win = api._window = FakeWindow()
    bottom = win.y + win.height
    assert api.fit(300) and win.calls == [(live.WIDTH, 300, 8 | 2)]
    api.fit(10_000)
    assert api.height == live.MAX_H
    api.fit(1)
    assert api.height == live.BAR_H
    assert api.fit("junk") == live.BAR_H
    # the mode menu is taller than the card may be, and its first row was cut off
    api.fit(10_000, True)
    assert api.height == live.MENU_H > live.MAX_H
    # with the bar high on the screen the window takes the room there is, and the bar does not move down
    api.fit(1)
    assert win.y + win.height == bottom
    win.y = 300
    api.fit(10_000, True)
    assert api.height == 300 + live.BAR_H and win.y == 0


def test_a_bar_moved_to_the_top_opens_downwards(edges):
    """What opens has to fit: up there the menu had no room above the bar and was cut to a strip that scrolled."""
    api = live.WindowApi((1920, 1080))
    win = api._window = FakeWindow()
    assert api.side(590) == "up"
    win.y = 100
    assert api.side(590) == "down"
    assert api.fit(590, True) == 590 and win.calls[-1] == (live.WIDTH, 590, 1 | 2)
    win.y = 100  # its upper edge stays
    assert api.side(300) == "down"  # still open: it does not turn over
    api.fit(live.BAR_H)
    win.y = 1080 - live.BAR_H - 200
    assert api.side(200) == "up" and api.fit(200) == 200 and win.calls[-1][2] == 8 | 2
    api.fit(1)
    win.y = -500  # a screen above the main one
    assert api.side(590) == "up"


@pytest.fixture
def windows(monkeypatch):
    """Windows, with the bar as window 1; `front`: which one has the keyboard, `under`: the first one below the bar."""
    import ctypes

    box = SimpleNamespace(front=1, under=7, brought=[], handed=[])
    user32 = SimpleNamespace(GetForegroundWindow=lambda: box.front, AllowSetForegroundWindow=box.handed.append)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(live.sys, "platform", "win32")
    monkeypatch.setattr(live, "_window_under", lambda hwnd: box.under)
    monkeypatch.setattr(live, "_bring", lambda hwnd: bool(box.brought.append(hwnd) or True))
    api = live.WindowApi((1920, 1080))
    api._window = SimpleNamespace(native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 1)))
    api.previous = 5  # opened over Discord
    box.api = api
    return box


def test_the_keyboard_goes_to_the_window_the_user_is_in_now(windows):
    assert windows.api.give_back() and windows.brought == [7]  # the browser they went on to, not Discord
    windows.under = 0  # not known: the last one that was
    assert windows.api.give_back() and windows.brought == [7, 7]


@pytest.mark.parametrize("code, window", [(1, True), (0, False), (None, False)])
def test_a_bar_that_dies_at_once_is_opened_in_a_browser_window(monkeypatch, code, window):
    """The shortcut did nothing at all where the bar's own window can't be made, and nobody said why."""
    import subprocess

    opened = []

    def wait(limit):
        if code is None:
            raise subprocess.TimeoutExpired("bar", limit)
        return code

    monkeypatch.setattr(live, "_browser_window", opened.append)
    live._opened(SimpleNamespace(wait=wait), "http://127.0.0.1:1/live")
    assert opened == (["http://127.0.0.1:1/live"] if window else [])


@pytest.mark.parametrize("stubborn", [0, 1, 2])
def test_a_window_windows_refuses_to_bring_is_asked_for_another_way(monkeypatch, stubborn):
    import ctypes

    did, state = [], {"front": 1, "left": stubborn}

    def bring(h, *a):
        did.append(getattr(h, "value", h))
        if state["left"]:
            state["left"] -= 1
            return 0
        state["front"] = 7
        return 1

    joins = []
    user32 = SimpleNamespace(GetForegroundWindow=lambda: state["front"], SetForegroundWindow=bring, SwitchToThisWindow=bring, BringWindowToTop=lambda h: 1,
                             GetWindowThreadProcessId=lambda h, p: 55, AttachThreadInput=lambda a, b, on: joins.append(on) or 1)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, kernel32=SimpleNamespace(GetCurrentThreadId=lambda: 44)), raising=False)
    assert live._bring(7) and did == [7] * (stubborn + 1) and joins == ([True, False] if stubborn else [])


def test_the_window_below_the_bar_is_the_first_one_a_user_works_in(monkeypatch):
    import ctypes
    from ctypes import wintypes

    from alice.app import live_attach

    # front to back: the bar (1), the taskbar, an overlay, one minimised, a tooltip, the browser, Discord
    rows = {2: ("", True, False, 900), 3: ("Overlay", True, False, 900), 4: ("Mail", True, True, 900), 5: ("Tip", True, False, 20),
            7: ("Browser", True, False, 900), 8: ("Discord", True, False, 900)}
    order = [1, *rows]

    def key(h):
        return getattr(h, "value", h)

    def rect(h, out):
        out._obj.right = out._obj.bottom = rows[key(h)][3]

    class GetWindow:
        def __call__(self, h, what):
            i = order.index(key(h)) + 1
            return order[i] if what == 2 and i < len(order) else None

    user32 = SimpleNamespace(GetWindow=GetWindow(), IsWindowVisible=lambda h: rows[key(h)][1], IsIconic=lambda h: rows[key(h)][2],
                             GetWindowTextW=lambda h, buf, n: setattr(buf, "value", rows[key(h)][0]), GetWindowRect=rect)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(live_attach, "_on_the_desktop", lambda h: h != 3)
    assert wintypes.HWND and live._window_under(1) == 7
    assert live._window_under(8) == 0


def test_the_bar_is_not_in_alices_pictures_while_she_works(windows):
    import ctypes

    asked = []
    ctypes.windll.user32.SetWindowDisplayAffinity = lambda h, how: asked.append((h, how)) or 1
    assert windows.api.unseen(True) and windows.api.unseen(False) and asked == [(1, 0x11), (1, 0)]


def test_a_window_the_user_already_went_to_is_left_alone(windows):
    windows.front = 9
    assert windows.api.give_back() and windows.brought == []


def test_the_shortcut_with_the_bar_open_brings_the_keyboard_to_it(windows):
    from alice.app import quick

    said = []
    qb = quick.QuickBar.__new__(quick.QuickBar)
    qb.state = SimpleNamespace(bus=SimpleNamespace(publish=said.append))
    qb.live_launcher = lambda url: pytest.fail("a second bar")
    live._bar["window"] = SimpleNamespace(poll=lambda: None)
    try:
        qb.open_live()
    finally:
        live._bar["window"] = None
    assert said == [{"type": "live", "focus": True}] and windows.handed == [-1]
    assert windows.api.focus() and windows.brought == [1]


def test_one_bar_and_a_closed_one_opens_again_at_once(monkeypatch):
    """For six seconds after it was closed the shortcut did nothing, and two quick presses opened two."""
    made = []

    class Proc:
        def __init__(self, *a, **k):
            self.code, self.stdin = None, io.BytesIO()
            made.append(self)

        def poll(self):
            return self.code

        def wait(self, limit):
            return 0

    monkeypatch.setattr(live, "has_webview", lambda: True)
    monkeypatch.setattr(live.subprocess, "Popen", Proc)
    monkeypatch.setitem(live._bar, "window", None)
    monkeypatch.setitem(live._bar, "seen", 0.0)
    live.launch("http://127.0.0.1:1/live")
    live.launch("http://127.0.0.1:1/live")
    assert len(made) == 1 and live.bar_open()
    live.mark_seen()
    made[0].code = 0  # closed
    assert not live.bar_open()
    live.launch("http://127.0.0.1:1/live")
    assert len(made) == 2


def test_a_question_that_waits_is_in_the_state_with_the_time_it_has_left():
    ui = SimpleNamespace(pending={"p": {"type": "permission", "id": "p", "pill": True, "seconds": 10.0, "until": live.time.monotonic() + 4}},
                         activity=None)
    row, = live._pending(SimpleNamespace(ui=ui))
    assert 3 < row["seconds"] <= 4 and "until" not in row and "until" in ui.pending["p"]
    assert live._pending(None) == []


@pytest.mark.parametrize("key, one_alice", [(True, True), (False, False)])
def test_the_bars_menu_turns_the_one_live_model_on_and_off(monkeypatch, key, one_alice):
    from alice.voice import one_model

    st, had, sets = fake_state(), {"one_alice": one_alice}, []
    monkeypatch.setattr(one_model, "has_key", lambda cfg: key)
    monkeypatch.setattr(one_model, "setting", lambda cfg, name: had.get(name, False))
    st.assistant_set = lambda *a: sets.append(a)
    st.bus = SimpleNamespace(publish=lambda ev: None)
    assert live.set_engine(st, True)["ok"] is key and sets == ([("live", "one_model", True)] if key else [])
    sets.clear()
    assert live.set_engine(st, False)["ok"]  # "Hey Alice" and the bar as one can't go on without it
    assert sets == [("live", "one_model", False)] + ([("live", "one_alice", False)] if one_alice else [])


def test_quick_bar_registers_the_live_shortcut(monkeypatch):
    from alice.app import quick

    opened = []

    class Srv:
        httpd = SimpleNamespace(server_address=("127.0.0.1", 4321))

        def __init__(self, *a, **k):
            pass

        def start(self):
            return self

    monkeypatch.setattr("alice.app.server.AppServer", Srv)
    monkeypatch.setattr(quick.QuickBar, "_write_url", lambda self: None)
    state = SimpleNamespace(token="tok")
    qb = quick.QuickBar(SimpleNamespace(data={"live": {"hotkey": "<ctrl>+<alt>+l"}}), state=state)
    qb.live_launcher = opened.append
    assert qb.hotkeys["live"] == "<ctrl>+<alt>+l"
    qb.open_live()
    assert opened == ["http://127.0.0.1:4321/live?t=tok"]


# ---------------------------------------------------------------------------------------------- the page
HTML = (STATIC / "live.html").read_text(encoding="utf-8")
CSS = (STATIC / "live.css").read_text(encoding="utf-8")
JS = (STATIC / "live.js").read_text(encoding="utf-8")
VIEW = (STATIC / "live-view.js").read_text(encoding="utf-8")  # what it looks like


def test_page_is_drawn_with_the_design_language():
    assert HTML.index('href="/static/atelier.css"') < HTML.index('href="/static/live.css"')
    assert "@layer base {" in CSS  # its own resets, in a layer: every rule after them wins
    assert "mode.js" in HTML  # light and dark follow the app's setting
    # no colour of its own: every colour is a token, a tint or a mix of them
    rules = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", rules)
    assert not re.findall(r"rgba?\(", rules)


@pytest.mark.parametrize("corner, failed, soft", [(0x102030, 0, True), (0, 0, False), (0x102030, 1, False)])
def test_the_window_is_see_through_or_cut_to_shape(monkeypatch, corner, failed, soft):
    """Smooth corners where Windows can do it; a black square round the bar is never left."""
    import ctypes
    from types import ModuleType

    colors = SimpleNamespace(Black="black", White="white", Transparent="none")
    monkeypatch.setitem(sys.modules, "System", ModuleType("System"))
    monkeypatch.setitem(sys.modules, "System.Drawing", ModuleType("System.Drawing"))
    sys.modules["System"].Action = lambda f: f  # type: ignore[attr-defined]
    sys.modules["System.Drawing"].Color = colors  # type: ignore[attr-defined]
    cuts = []

    class Fn:
        def __init__(self, f):
            self.f = f

        def __call__(self, *a):
            return self.f(*a)

    user = SimpleNamespace(SetWindowRgn=lambda h, r, d: cuts.append(r), GetWindowRect=lambda h, r: 1, GetDC=Fn(lambda h: 5), ReleaseDC=lambda h, d: 1,
                           GetDpiForWindow=lambda h: 96)
    gdi = SimpleNamespace(CreateRectRgn=Fn(lambda *a: 9), DeleteObject=lambda h: 1, GetPixel=lambda d, x, y: corner,
                          CreateRoundRectRgn=lambda *a: a, CombineRgn=lambda *a: 1)
    dwm = SimpleNamespace(DwmEnableBlurBehindWindow=lambda h, b: failed)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user, gdi32=gdi, dwmapi=dwm), raising=False)
    monkeypatch.setattr(live.sys, "platform", "win32")
    form = SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 1), BackColor="white", webview=SimpleNamespace(DefaultBackgroundColor="white"),
                           Invoke=lambda f: f(), Refresh=lambda: None)
    api = live.WindowApi((1920, 1080))
    api._window = SimpleNamespace(native=form)
    monkeypatch.setattr(live, "_window_size", lambda h, s: (640, 72))
    got = api.shape([[7, 7, 626, 58, 28]])
    assert (got == "soft") is soft and api._soft is soft
    assert (form.BackColor, form.webview.DefaultBackgroundColor) == (("black", "none") if soft else ("white", "white"))
    assert cuts == [None] if soft else cuts[-1] is not None


def test_a_dark_windows_draws_no_square_round_the_bar(monkeypatch):
    """pywebview gives a window Mica on a dark Windows, and again whenever a Windows setting changes."""
    set_, forms = [], SimpleNamespace()
    forms.DwmSetWindowAttribute = lambda hwnd, attr, value, size=4: set_.append((hwnd, attr, value))
    monkeypatch.setitem(sys.modules, "webview.platforms.winforms", forms)
    live._no_backdrop(7)
    live._no_backdrop(7)  # not wrapped twice
    forms.DwmSetWindowAttribute(7, 20, 1)
    forms.DwmSetWindowAttribute(7, 38, 2)  # what pywebview does at a change
    assert set_ == [(7, 38, 1), (7, 38, 1), (7, 20, 1), (7, 38, 1)]


def test_what_is_open_and_the_bar_are_one_surface():
    """The menu and every card stood apart from the bar, with the desktop showing in between."""
    shell = HTML[HTML.index('id="shell"'):]
    assert shell.index('id="card"') < shell.index('id="menu"') < shell.index('id="bar"') and "lv-glass" not in HTML + CSS
    rules = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert "position: absolute" not in re.search(r"\.lv-menu \{[^}]*\}", rules).group(0)
    # one scale: 2 (two lines of one thing), 4, 8, 12, 16; where a round thing meets a round end the distance follows the shape
    own = {"0", "1px", "2px", "4px", "6px", "8px", "7px", "10px", "14px", "20px", "34px"}
    for prop, value in re.findall(r"\b(gap|padding(?:-[a-z-]+)?|margin(?:-[a-z-]+)?): ([^;]+);", rules):
        while "(" in value:  # what a token or a sum gives is on the scale
            value = re.sub(r"[a-z-]*\([^()]*\)", "", value)
        for part in value.split():
            assert part.lstrip("-") in own | {"auto"}, (prop, value)


def test_page_has_the_bar_card_and_menu():
    for part in ('id="bar"', 'id="card"', 'id="menu"', 'id="q"', 'id="mic"', 'id="stop"', 'id="mode"', 'id="ask"',
                 'id="plan"', 'id="taken"', 'id="steps"', 'id="reply"'):
        assert part in HTML, part
    assert "pywebview-drag-region" not in HTML and "pywebviewMoveWindow" in JS  # the page moves its frameless window itself


def test_every_mode_has_a_tint_name_and_icon():
    for mode in MODES:
        key = mode if re.fullmatch(r"\w+", mode) else json.dumps(mode)
        assert re.search(rf"\b{key}: \{{ tint: \"\w+\"", VIEW), mode
        assert re.search(rf"\b{key}: '<", VIEW), mode


def test_safety_gate_question_shows_in_the_bar_with_its_countdown():
    assert 'ev.name === "safety_gate"' in JS and "startAsk(ev)" in JS
    assert '/api/permission", { id, answer: ans }' in JS


def test_esc_twice_stops_and_stop_calls_the_server():
    assert '"/api/stop"' in JS and "now - lastEsc < 700" in JS


def test_page_is_served_and_its_files_are_static():
    from alice.app import server

    assert server.STATIC_FILES["live.js"] == "text/javascript" and server.STATIC_FILES["live.css"] == "text/css"
    src = Path(server.__file__).read_text(encoding="utf-8")
    assert 'u.path == "/live"' in src and '_send_page("live.html"' in src
    assert 'p == "/api/live/mode"' in src and 'u.path == "/api/live/state"' in src
    # the sidebar's button may open a window on this computer only, never from the phone or the LAN
    i = src.index('p == "/api/live/open"')
    assert '"local only"' in src[i:i + 600]


def test_sidebar_has_the_live_button():
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    assert index.count('id="liveBtn"') == 1
    assert '$("#liveBtn").addEventListener("click", () => api("/api/live/open", {}))' in (STATIC / "pane.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("platform,shadow", [("win32", False), ("darwin", True)])
def test_the_bars_window_has_no_square_frame_on_windows(monkeypatch, platform, shadow):
    """The cut-away corners were drawn white, with a border around the whole square, because of the window's shadow."""
    import types

    from alice.app import quick

    seen = {}
    monkeypatch.setattr(live.sys, "platform", platform)
    monkeypatch.setattr(quick, "screen_size", lambda: (1920, 1080))
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(
        create_window=lambda *a, **kw: seen.update(kw) or "win", start=lambda: seen.update(started=True)))
    assert live.window_main("http://127.0.0.1:9000/live?t=x") == 0
    assert seen["shadow"] is shadow and seen["frameless"] and seen["started"]
    assert seen["js_api"]._window == "win" and "window" not in vars(seen["js_api"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_the_page_can_ask_its_window_on_macos_too():
    """#1634: pywebview builds its functions with `new Function` there, which the page's Content Security Policy refuses:
    the bar could not grow for its card."""
    script = (STATIC / "window-api.js").read_text(encoding="utf-8") + """
const sent = [];
globalThis.window = { addEventListener: (_n, f) => { window.ready = f; } };
let calls = 0;
whenWinApi(() => { calls += 1; });
if (winApi() !== null || calls) throw new Error("a browser has no window to ask");
window.pywebview = { platform: "edgechromium", api: {} };
window.ready();
if (calls) throw new Error("ready before its functions are there");
window.pywebview.api.fit = (h) => { sent.push(["fit", h]); return "later"; };
window.ready(); window.ready();
if (calls !== 1 || winApi().fit(300) !== "later" || winApi().aside) throw new Error("Windows: pywebview's own functions");
window.pywebview = { platform: "cocoa", api: {}, _jsApiCallback: (name, args, id) => { if (!/^[0-9]+$/.test(id)) throw new Error(id); sent.push([name, ...args]); } };
whenWinApi(() => { calls += 1; });
winApi().fit(420, true); winApi().aside(false);
if (calls !== 2 || winApi().then) throw new Error("macOS: " + calls);
console.log(JSON.stringify(sent));
process.exit(0);
"""
    p = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == [["fit", 300], ["fit", 420, True], ["aside", False]]
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    assert html.index("window-api.js") < html.index("/static/live.js")
    assert "window.pywebview.api" not in (STATIC / "live.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("theirs, dots, expected", [
    (2, {1: 120, 2: 120}, (1536, 0, 1536, 864)),  # both at 125 %
    (2, {1: 96, 2: 144}, None),  # another scale: the main one
    (1, {1: 120}, None),
])
def test_the_bar_opens_on_the_monitor_the_user_works_on(monkeypatch, theirs, dots, expected):
    import ctypes

    aware = []

    class Fn:
        def __init__(self, f):
            self.f = f

        def __call__(self, *a):
            return self.f(*a)

    def info(m, p):
        p._obj.whole.left, p._obj.whole.top, p._obj.whole.right, p._obj.whole.bottom = 1920, 0, 3840, 1080
        return 1

    def dpi(m, kind, x, y):
        x._obj.value = dots[m.value]
        return 0

    user = SimpleNamespace(MonitorFromWindow=Fn(lambda h, f: theirs), MonitorFromPoint=Fn(lambda p, f: 1), GetMonitorInfoW=info,
                           SetThreadDpiAwarenessContext=Fn(lambda c: aware.append(c.value) or 7))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user, shcore=SimpleNamespace(GetDpiForMonitor=dpi)), raising=False)
    assert live.monitor_in_use(55) == expected
    assert len(aware) == 2 and aware[1] == 7  # put back as it was


def test_on_a_monitor_below_the_main_one_it_opens_as_on_the_main_one(edges):
    api = live.WindowApi((1920, 1080))
    api.top = 1080
    win = api._window = FakeWindow()
    win.y = 1080 + 100
    assert api.side(590) == "down"
    win.y = 1080 + 900
    assert api.side(590) == "up" and api.fit(590, True) == 590


def test_the_look_chosen_in_alice_is_the_bars_too(monkeypatch):
    from alice import session as sess

    meta, told = {}, []
    monkeypatch.setattr(sess, "load_meta", lambda: {sess.LIVE_SID: dict(meta)})
    monkeypatch.setattr(sess, "set_meta", lambda sid, **k: meta.update(k))
    state = SimpleNamespace(bus=SimpleNamespace(publish=told.append))
    assert live._theme() == "system"
    assert live.set_theme(state, "dark") and live.set_theme(state, "dark") and not live.set_theme(state, "pink")
    assert live._theme() == "dark" and told == [{"type": "live", "theme": "dark"}]
