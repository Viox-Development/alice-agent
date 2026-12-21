"""ALICE Live (#1538): the bar's mode, state, window and page."""

from __future__ import annotations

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
    cmd = live.window_command("http://127.0.0.1:1/live?t=x", python="py")
    assert cmd == ["py", "-m", "alice.app.live", "http://127.0.0.1:1/live?t=x"]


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
    def __init__(self):
        self.x, self.y, self.calls = 640, 936, []

    def resize(self, w, h):
        self.calls.append(("resize", w, h))

    def move(self, x, y):
        self.calls.append(("move", x, y))
        self.x, self.y = x, y


def test_fit_grows_the_window_upwards_and_keeps_the_bar_in_place():
    api = live.WindowApi((1920, 1080))
    api._window = FakeWindow()
    assert api.fit(300)
    assert api._window.calls == [("resize", live.WIDTH, 300), ("move", 640, 936 + live.BAR_H - 300)]
    api.fit(10_000)
    assert api.height == live.MAX_H
    api.fit(1)
    assert api.height == live.BAR_H
    assert api.fit("junk") is False
    # the mode menu is taller than the card may be, and its first row was cut off
    api.fit(10_000, True)
    assert api.height == live.MENU_H > live.MAX_H
    # with the bar high on the screen the window takes the room there is, and the bar does not move down
    api.fit(1)
    api._window.x, api._window.y = 640, 300
    api.fit(10_000, True)
    assert api.height == 300 + live.BAR_H and api._window.calls[-1] == ("move", 640, 0)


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


def test_page_is_drawn_with_the_design_language():
    assert HTML.index('href="/static/alice-ui.css"') < HTML.index('href="/static/atelier.css"') < HTML.index('href="/static/live.css"')
    assert "duet-mode.js" in HTML  # light and dark follow the app's setting
    # no colour of its own: every colour is a token, a tint or a mix of them
    rules = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", rules)
    assert not re.findall(r"rgba?\(", rules)


def test_page_has_the_bar_card_and_menu():
    for part in ('id="bar"', 'id="card"', 'id="menu"', 'id="q"', 'id="mic"', 'id="stop"', 'id="mode"', 'id="ask"',
                 'id="plan"', 'id="taken"', 'id="steps"', 'id="reply"'):
        assert part in HTML, part
    assert "pywebview-drag-region" in HTML  # the frameless window is moved by its bar


def test_every_mode_has_a_tint_name_and_icon():
    for mode in MODES:
        key = mode if re.fullmatch(r"\w+", mode) else json.dumps(mode)
        assert re.search(rf"\b{key}: \{{ tint: \"\w+\"", JS), mode
        assert re.search(rf"\b{key}: '<", JS), mode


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
