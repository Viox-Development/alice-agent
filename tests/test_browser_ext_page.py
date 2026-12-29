"""alice/tools/browser_ext.py beyond the end-to-end tests in tests/test_browser_ext.py: the hub's request checks,
message handling and timeouts, pairing, and the Playwright stand-in (page, element, keyboard, mouse, session).
The extension, the real mouse/keyboard and the HUD are faked; no browser, socket server or input device is used."""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import io
import json
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from alice.hud import client
from alice.tools import browser, browser_ext, computer
from alice.tools.base import ToolError

PLACE = {"left": 10, "top": 20, "width": 100, "height": 30, "sx": 0, "sy": 0, "ow": 1000, "oh": 800, "iw": 1000,
         "ih": 720, "dpr": 1.0, "visible": True}


class Hub:
    """The extension: answers per method, records every call."""

    connected = True

    def __init__(self, **answers):
        self.calls: list[tuple[str, float, dict]] = []
        self.answers = {"tab": lambda p: {"id": p["tabId"], "url": "https://site.example/a", "title": "Site"},
                        "focus": lambda p: {"id": p["tabId"], "url": "https://site.example/a", "title": "Site"},
                        "run": lambda p: self.run(p["fn"], p["args"]), **answers}
        self.place = dict(PLACE)
        self.missing: set[int] = set()

    def run(self, fn, args):
        if fn == "place":
            if args and args[0] in self.missing:
                raise ToolError("no such element")
            return self.place
        return {"fn": fn, "args": args}

    def call(self, method, _timeout=browser_ext.CALL_TIMEOUT, **params):
        self.calls.append((method, _timeout, params))
        answer = self.answers.get(method)
        if isinstance(answer, Exception):
            raise answer
        return answer(params) if callable(answer) else answer

    def runs(self, fn=None):
        return [p for m, _t, p in self.calls if m == "run" and (fn is None or p["fn"] == fn)]

    def fail_all(self, reason):
        self.failed = reason


@pytest.fixture
def no_os(monkeypatch):
    """Not Windows: every action stays inside the page."""
    monkeypatch.setattr(browser_ext, "_os_ok", lambda: False)


class PyAutoGui:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: self.calls.append((name, a, k))


@pytest.fixture
def os_input(monkeypatch):
    """Windows with the browser window in front: the real mouse and keyboard are faked."""
    pg = PyAutoGui()
    keys = []
    monkeypatch.setattr(browser_ext, "_os_ok", lambda: True)
    monkeypatch.setattr(browser_ext.time, "sleep", lambda s: None)
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    monkeypatch.setattr(computer, "_dpi_aware", lambda: None)
    monkeypatch.setattr(computer, "press_keys", lambda k: keys.append(("press", k)))
    monkeypatch.setattr(computer, "type_text", lambda t: keys.append(("type", t)))
    monkeypatch.setattr(client, "active", False)
    return SimpleNamespace(pg=pg, keys=keys)


def session(hub=None):
    hub = hub or Hub()
    return browser_ext.ExtBrowserSession(hub), hub


def page(hub=None, tab=None):
    s, hub = session(hub)
    p = s.page_for(tab or {"id": 4, "url": "https://site.example/a", "title": "Site"})
    s.page = p
    return p, hub


# -- hub: request checks, messages, calls ---------------------------------------------------------------------------


class Conn:
    def respond(self, status, body):
        return (status, body)


def request(path=browser_ext.PATH, origin="chrome-extension://abc"):
    return SimpleNamespace(path=path, headers={"Origin": origin} if origin is not None else {})


def test_only_the_extension_path_and_origin_are_let_in():
    h = browser_ext.ExtHub(0)
    assert h._check(Conn(), request(path="/other")) == (404, "not found\n")
    assert h._check(Conn(), request(origin="https://evil.example")) == (403, "forbidden\n")
    assert h._check(Conn(), request(origin=None)) == (403, "forbidden\n")  # no Origin at all
    assert h._check(Conn(), request()) is None  # the first extension is paired
    assert h._check(Conn(), request(origin="chrome-extension://impostor/")) == (403, "forbidden\n")


class FakeWs:
    def __init__(self, messages):
        self.messages = list(messages)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.messages:
            raise StopAsyncIteration
        m = self.messages.pop(0)
        if isinstance(m, Exception):
            raise m
        return m

    async def close(self):
        self.closed = True


def test_messages_answer_their_pending_calls():
    logs = []
    h = browser_ext.ExtHub(0, log=logs.append)
    ok, bad, done = concurrent.futures.Future(), concurrent.futures.Future(), concurrent.futures.Future()
    done.set_result("already")
    h.pending = {1: ok, 2: bad, 3: done}
    ws = FakeWs(["not json", json.dumps({"hello": {"version": "2.0"}}), json.dumps({"id": 1, "result": [1, 2]}),
                 json.dumps({"id": 2, "error": "tab crashed"}), json.dumps({"id": 3, "result": "late"}),
                 json.dumps({"id": 99, "result": "nobody asked"}), json.dumps({"result": "no id"})])
    asyncio.run(h._handle(ws))
    assert h.info == {"version": "2.0"}
    assert ok.result() == [1, 2]
    with pytest.raises(ToolError, match="browser extension: tab crashed"):
        bad.result()
    assert done.result() == "already"
    assert h.ws is None and logs == ["extension connected", "extension disconnected"]


def test_a_dropped_connection_fails_every_waiting_call():
    h = browser_ext.ExtHub(0)
    fut = concurrent.futures.Future()
    h.pending = {5: fut}
    asyncio.run(h._handle(FakeWs([ConnectionResetError("gone")])))
    with pytest.raises(ConnectionError, match="connection dropped"):
        fut.result()
    assert h.pending == {} and not h.connected


def test_a_new_extension_connection_closes_the_old_one():
    h = browser_ext.ExtHub(0)
    old = FakeWs([])
    h.ws = old
    asyncio.run(h._handle(FakeWs([])))
    assert old.closed


def test_old_connection_ending_after_a_new_one_leaves_the_new_calls_alone():
    h = browser_ext.ExtHub(0)
    newer, fut = FakeWs([]), concurrent.futures.Future()

    class Old(FakeWs):
        async def __anext__(self):
            h.ws, h.pending = newer, {1: fut}  # another connection took over meanwhile
            raise StopAsyncIteration

    asyncio.run(h._handle(Old([])))
    assert h.ws is newer and not fut.done() and h.pending == {1: fut}


def test_fail_all_skips_finished_calls():
    h = browser_ext.ExtHub(0)
    waiting, finished = concurrent.futures.Future(), concurrent.futures.Future()
    finished.set_result(1)
    h.pending = {1: waiting, 2: finished}
    h.fail_all("stopped")
    with pytest.raises(ConnectionError, match="stopped"):
        waiting.result()
    assert finished.result() == 1 and h.pending == {}


def test_call_sends_a_numbered_request_and_returns_the_answer(monkeypatch):
    h = browser_ext.ExtHub(0)
    sent = []

    class Ws:
        async def send(self, raw):
            sent.append(json.loads(raw))
            h.pending[sent[-1]["id"]].set_result({"ok": sent[-1]["method"]})

    h.ws, h.loop = Ws(), object()
    monkeypatch.setattr(browser_ext.asyncio, "run_coroutine_threadsafe", lambda coro, loop: asyncio.run(coro))
    assert h.call("tabs", tabId=3) == {"ok": "tabs"}
    assert h.call("tab") == {"ok": "tab"}
    assert sent == [{"id": 1, "method": "tabs", "params": {"tabId": 3}}, {"id": 2, "method": "tab", "params": {}}]
    assert h.pending == {}


def test_call_that_gets_no_answer_times_out_with_a_clear_message(monkeypatch):
    h = browser_ext.ExtHub(0)

    class Ws:
        async def send(self, raw):
            pass

    h.ws, h.loop = Ws(), object()
    monkeypatch.setattr(browser_ext.asyncio, "run_coroutine_threadsafe", lambda coro, loop: asyncio.run(coro))
    with pytest.raises(ToolError, match=r"did not answer within 0 s \(capture\); the tab may be frozen"):
        h.call("capture", 0.01)
    assert h.pending == {}  # the timed-out call is not left behind


def test_call_without_a_server_loop_is_not_connected():
    h = browser_ext.ExtHub(0)
    h.ws = object()  # connected socket but the loop never started
    with pytest.raises(ConnectionError, match="not connected"):
        h.call("tabs")


def test_a_busy_port_is_logged_and_the_hub_still_starts(monkeypatch):
    logs = []
    h = browser_ext.ExtHub(0, log=logs.append)

    async def busy():
        raise OSError("address already in use")

    monkeypatch.setattr(h, "_serve", busy)
    assert h.start() is h
    assert h.error == "address already in use" and not h.connected
    assert logs == ["could not start the extension server: address already in use"]


def test_start_hub_starts_once_and_hub_only_returns_a_connected_one(monkeypatch):
    started = []
    monkeypatch.setattr(browser_ext, "_HUB", None)
    monkeypatch.setattr(browser_ext.ExtHub, "start", lambda self: started.append(self) or self)
    h = browser_ext.start_hub(1234, allowed_ids=[" id1 ", ""])
    assert browser_ext.start_hub() is h and started == [h]
    assert h.port == 1234 and h.allowed_ids == ("id1",)
    assert browser_ext.hub() is None  # nothing connected yet
    h.ws = object()
    assert browser_ext.hub() is h


def test_pairing_survives_a_file_that_cannot_be_written(monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x")
    monkeypatch.setattr(browser_ext, "pin_path", lambda: blocked / "browser-ext-id")  # parent is a file
    browser_ext.pin_id("abc")  # no exception
    assert browser_ext.read_pinned_id() == ""


def test_pairing_hides_the_id_file_from_the_sandbox(monkeypatch):
    hidden = []
    import alice.sandbox

    monkeypatch.setattr(alice.sandbox, "hide_from_sandbox", lambda p: hidden.append(p) or True)
    browser_ext.pin_id("abc")
    assert browser_ext.read_pinned_id() == "abc" and hidden == [browser_ext.pin_path()]


# -- small helpers --------------------------------------------------------------------------------------------------


def test_real_input_only_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert browser_ext._os_ok() is False
    monkeypatch.setattr(sys, "platform", "win32")
    assert browser_ext._os_ok() is True


@pytest.mark.parametrize("keys, expected", [
    ("Control+A", "ctrl+a"), ("Meta", "win"), ("ArrowDown", "down"), ("Escape", "esc"), ("Shift+Tab", "shift+tab"),
    ("Control++", "ctrl"),  # an empty part is dropped
])
def test_playwright_key_names_become_os_key_names(keys, expected):
    assert browser_ext._os_keys(keys) == expected


def test_center_of_an_element_on_screen():
    assert browser_ext._center(PLACE) == (60, 115)  # left 10+50, toolbar 80 + top 20 + 15
    assert browser_ext._center({**PLACE, "visible": False}) is None


def test_viewport_point_maps_page_pixels_to_the_screen():
    assert browser_ext._viewport_point(PLACE, 100, 50) == (100, 130)  # toolbar 80
    hidpi = {**PLACE, "sx": 10, "sy": 20, "ow": 1016, "oh": 808, "dpr": 1.5}  # side frame 8, toolbar 80
    assert browser_ext._viewport_point(hidpi, 100, 50) == (round(118 * 1.5), round(150 * 1.5))
    assert browser_ext._viewport_point({**PLACE, "visible": False}, 1, 1) is None
    assert browser_ext._viewport_point(None, 1, 1) is None
    assert browser_ext._viewport_point({"visible": True}, 1, 1) is None
    assert browser_ext._viewport_point({**PLACE, "dpr": "x"}, 1, 1) is None


# -- page -----------------------------------------------------------------------------------------------------------


def test_page_calls_carry_the_tab_id():
    p, hub = page()
    assert p.call("wait", 3.0, timeout=1000) is None
    assert hub.calls[-1] == ("wait", 3.0, {"tabId": 4, "timeout": 1000})


def test_browser_own_pages_get_a_clear_message():
    for msg in ("Cannot access a chrome:// URL", "The extensions gallery cannot be scripted."):
        p, _hub = page(Hub(run=ToolError(f"browser extension: {msg}")))
        with pytest.raises(ToolError, match="the browser's own page"):
            p.run("text")
    p, _hub = page(Hub(run=ToolError("browser extension: something else")))
    with pytest.raises(ToolError, match="something else"):
        p.run("text")


def test_url_and_title_follow_the_tab_and_keep_the_last_state_when_it_is_gone():
    p, hub = page()
    assert p.url == "https://site.example/a" and p.title() == "Site" and not p.is_closed()
    hub.answers["tab"] = ToolError("no tab")
    assert p.url == "https://site.example/a"  # last known state
    assert p.is_closed()


def test_navigation_updates_the_tab_and_waits_longer_than_the_page_timeout():
    p, hub = page(Hub(navigate=lambda prm: {"id": 4, "url": prm["url"], "title": "New"}, back=None, wait=None))
    p.goto("https://other.example", timeout=30000)
    assert hub.calls[-1] == ("navigate", 32.0, {"tabId": 4, "url": "https://other.example", "timeout": 30000})
    p.go_back(timeout=10000)  # no answer: the tab state stays
    assert hub.calls[-1] == ("back", 12.0, {"tabId": 4, "timeout": 10000})
    assert p._tab["url"] == "https://other.example"
    p.wait_for_load_state(timeout=4000)
    assert hub.calls[-1] == ("wait", 6.0, {"tabId": 4, "timeout": 4000})


def test_wait_for_timeout_sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(browser_ext.time, "sleep", slept.append)
    p, _hub = page()
    p.wait_for_timeout(250)
    assert slept == [0.25]


def test_bring_to_front_keeps_the_tab_when_focus_answers_nothing():
    p, hub = page(Hub(focus=None))
    before = p._tab
    p.bring_to_front()
    assert p._tab is before


def test_evaluate_maps_known_scripts_to_page_functions_and_runs_the_rest():
    p, hub = page(Hub(eval=lambda prm: prm["code"]))
    assert p.evaluate(browser.TEXT_JS) == {"fn": "text", "args": []}
    assert p.evaluate(browser.SNAPSHOT_JS) == {"fn": "snapshot", "args": [120]}
    assert p.evaluate(browser.SNAPSHOT_JS, 40) == {"fn": "snapshot", "args": [40]}
    assert p.evaluate("() => [innerWidth, innerHeight]") == {"fn": "viewport", "args": []}
    assert p.evaluate(" document.title ") == {"fn": "title", "args": []}
    assert p.evaluate("1 + 1") == "1 + 1"
    assert p.evaluate("(x) => x.n", {"n": 2}) == '((x) => x.n)({"n": 2})'


def png(size=(4, 3)):
    buf = io.BytesIO()
    Image.new("RGB", size, (10, 200, 30)).save(buf, "PNG")
    return buf.getvalue()


def test_screenshot_decodes_the_data_url_and_can_make_a_jpeg():
    data = "data:image/png;base64," + base64.b64encode(png()).decode()
    p, hub = page(Hub(capture=data))
    assert p.screenshot() == png()
    assert hub.calls[-1][:2] == ("capture", 17.0)
    jpg = p.screenshot(type="jpeg", quality=50, timeout=5000)
    size = Image.open(io.BytesIO(jpg)).size  # decoded outside the assert, so it also runs under python -O
    assert jpg[:3] == b"\xff\xd8\xff" and size == (4, 3)
    assert hub.calls[-1][:2] == ("capture", 7.0)


def test_locator_only_takes_snapshot_ids():
    p, _hub = page()
    assert p.locator('[data-alice-id="12"]').id == 12
    with pytest.raises(ToolError, match="only snapshot IDs"):
        p.locator("button.submit")


def test_os_focus_needs_windows_a_visible_window_and_a_working_tab(monkeypatch):
    monkeypatch.setattr(browser_ext.time, "sleep", lambda s: None)
    p, hub = page()
    monkeypatch.setattr(browser_ext, "_os_ok", lambda: False)
    assert not p.os_focus() and hub.calls == []
    monkeypatch.setattr(browser_ext, "_os_ok", lambda: True)
    assert p.os_focus()
    hub.place = {**PLACE, "visible": False}
    assert not p.os_focus()
    hub.answers["focus"] = ToolError("window gone")
    assert not p.os_focus()
    hub.answers["focus"] = lambda prm: {"id": 4}
    hub.answers["run"] = ToolError("cannot measure")
    assert not p.os_focus()


# -- keyboard and mouse ---------------------------------------------------------------------------------------------


def test_keys_go_into_the_page_when_the_window_is_not_in_front(no_os):
    p, hub = page()
    p.keyboard.press("Control+Enter")
    assert hub.runs("key") == [{"tabId": 4, "fn": "key", "args": ["Enter", ["control"]]}]
    with pytest.raises(ToolError, match="use the type action"):
        p.keyboard.type("hello")


def test_keys_use_the_real_keyboard_when_the_window_is_in_front(os_input):
    p, hub = page()
    p.keyboard.press("Control+A")
    p.keyboard.type("merhaba")
    p.keyboard.down("Shift")
    p.keyboard.up("Shift")
    assert os_input.keys == [("press", "ctrl+a"), ("type", "merhaba")]
    assert [c[:2] for c in os_input.pg.calls] == [("keyDown", ("shift",)), ("keyUp", ("shift",))]
    assert hub.runs("key") == []


def test_holding_a_key_needs_the_window_in_front(no_os, monkeypatch):
    pg = PyAutoGui()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    p, _hub = page()
    p.keyboard.down("Shift")
    assert pg.calls == []


def test_wheel_scrolls_inside_the_page(no_os):
    p, hub = page()
    p.mouse.wheel(0, 400)
    assert hub.runs("scroll") == [{"tabId": 4, "fn": "scroll", "args": [400]}]


def test_mouse_click_moves_the_hud_cursor_and_clicks_on_screen(os_input, monkeypatch):
    shown = []
    from alice.hud import views

    monkeypatch.setattr(client, "active", True)
    monkeypatch.setattr(client, "send", lambda msg: True)
    monkeypatch.setattr(views, "click_target", lambda x, y, action: shown.append((x, y, action)))
    p, _hub = page()
    p.mouse.click(100, 50, button="right", click_count=2)
    assert shown == [(100, 130, "right_click")]
    assert os_input.pg.calls == [("click", (100, 130), {"clicks": 2, "button": "right", "interval": 0.08})]


def test_mouse_move_down_and_up(os_input):
    p, _hub = page()
    p.mouse.move(10, 10, steps=8)
    p.mouse.down()
    p.mouse.up()
    assert os_input.pg.calls[0] == ("moveTo", (10, 90), {"duration": 0.1})
    assert [c[0] for c in os_input.pg.calls[1:]] == ["mouseDown", "mouseUp"]
    assert p.mouse._at == (10, 10)


def test_mouse_needs_a_window_in_front_and_visible(no_os, monkeypatch):
    p, hub = page()
    with pytest.raises(ToolError, match="bring the browser window to the front"):
        p.mouse.click(1, 1)
    monkeypatch.setattr(browser_ext, "_os_ok", lambda: True)
    monkeypatch.setattr(browser_ext.time, "sleep", lambda s: None)
    monkeypatch.setattr(p, "os_focus", lambda: True)
    hub.place = {**PLACE, "visible": False}
    with pytest.raises(ToolError, match="isn't visible"):
        p.mouse.move(1, 1)


# -- elements -------------------------------------------------------------------------------------------------------


def test_element_actions_inside_the_page(no_os):
    p, hub = page()
    loc = p.locator('[data-alice-id="7"]')
    assert loc.first is loc and loc.count() == 1
    loc.scroll_into_view_if_needed()
    loc.click()
    loc.dblclick()
    loc.fill(42)
    loc.press("Enter")
    assert loc.select_option("Ankara") == {"fn": "select", "args": [7, "Ankara"]}
    assert [(r["fn"], r["args"]) for r in hub.runs() if r["fn"] != "place"] == [
        ("reveal", [7]), ("click", [7, "left", 1]), ("click", [7, "left", 2]), ("fill", [7, "42"]), ("focus", [7]),
        ("key", ["Enter"]), ("select", [7, "Ankara"])]
    hub.missing.add(8)
    assert p.locator('[data-alice-id="8"]').count() == 0


def test_element_evaluate_supports_only_place_and_outline(no_os):
    p, hub = page()
    loc = p.locator('[data-alice-id="3"]')
    assert loc.evaluate(browser.PLACE_JS) == PLACE
    assert loc.evaluate(browser.OUTLINE_JS) == {"fn": "outline", "args": [3]}
    with pytest.raises(ToolError, match="arbitrary JS"):
        loc.evaluate("el => el.value")


def test_element_click_and_drag_use_the_real_mouse_when_in_front(os_input):
    p, _hub = page()
    a, b = p.locator('[data-alice-id="1"]'), p.locator('[data-alice-id="2"]')
    a.click()
    a.drag_to(b)
    names = [c[0] for c in os_input.pg.calls]
    assert names == ["click", "moveTo", "mouseDown", "moveTo", "mouseUp"]
    assert os_input.pg.calls[0][1] == (60, 115)
    assert os_input.pg.calls[3] == ("moveTo", (60, 115), {"duration": 0.5})


def test_extension_held_key_and_mouse_released_by_double_escape(os_input, monkeypatch):
    from alice.safety import killswitch

    ks, tracker = killswitch.global_kill_switch, killswitch.held_tracker
    monkeypatch.setattr(killswitch, "_pyautogui", lambda: os_input.pg)
    ks.reset()
    try:
        p, _ = page()
        p.keyboard.down("Shift")
        p.mouse.down()
        assert tracker.held_keys == ("shift",)
        assert tracker.held_mouse_buttons == ("left",)
        assert not ks.notify_esc(100.0)
        assert ks.notify_esc(100.1)
        assert ("keyUp", ("shift",), {}) in os_input.pg.calls
        assert ("mouseUp", (), {"button": "left"}) in os_input.pg.calls
        assert not tracker.held_keys and not tracker.held_mouse_buttons
    finally:
        tracker.release_all(os_input.pg)
        ks.reset()


def test_extension_drag_double_escape_releases_mouse_during_move(os_input, monkeypatch):
    from alice.safety import killswitch

    ks, tracker = killswitch.global_kill_switch, killswitch.held_tracker
    monkeypatch.setattr(killswitch, "_pyautogui", lambda: os_input.pg)
    original_move = os_input.pg.moveTo
    ks.reset()

    def move(*args, **kwargs):
        original_move(*args, **kwargs)
        if kwargs.get("duration") == 0.5:
            assert tracker.held_mouse_buttons == ("left",)
            ks.notify_esc(100.0)
            ks.notify_esc(100.1)
            assert ("mouseUp", (), {"button": "left"}) in os_input.pg.calls

    monkeypatch.setattr(os_input.pg, "moveTo", move, raising=False)
    try:
        p, _ = page()
        with pytest.raises(ToolError, match="aborted by the kill switch"):
            p.locator('[data-alice-id="1"]').drag_to(p.locator('[data-alice-id="2"]'))
        assert not tracker.held_mouse_buttons
    finally:
        tracker.release_all(os_input.pg)
        ks.reset()


def test_extension_abort_during_key_down_leaves_no_held_key(os_input, monkeypatch):
    from alice.safety import killswitch

    ks, tracker = killswitch.global_kill_switch, killswitch.held_tracker
    monkeypatch.setattr(killswitch, "_pyautogui", lambda: os_input.pg)
    original_down = os_input.pg.keyDown
    ks.reset()

    def down(key):
        ks.notify_esc(100.0)
        ks.notify_esc(100.1)
        original_down(key)  # simulated down completes after abort's release

    monkeypatch.setattr(os_input.pg, "keyDown", down, raising=False)
    try:
        p, _ = page()
        with pytest.raises(ToolError, match="aborted by the kill switch"):
            p.keyboard.down("Shift")
        assert os_input.pg.calls[-1] == ("keyUp", ("shift",), {})
        assert not tracker.held_keys
    finally:
        tracker.release_all(os_input.pg)
        ks.reset()


def test_drag_needs_the_window_in_front(no_os):
    p, _hub = page()
    with pytest.raises(ToolError, match="dragging needs the browser window"):
        p.locator('[data-alice-id="1"]').drag_to(p.locator('[data-alice-id="2"]'))


# -- session --------------------------------------------------------------------------------------------------------


def tabs_hub(tabs, focused=9):
    created = []

    def create(prm):
        t = {"id": 50 + len(created), "windowId": focused, "url": "about:blank", "title": "", "active": True}
        created.append(t)
        return t

    hub = Hub(tabs={"tabs": tabs, "focusedWindow": focused}, create=create,
              tab=lambda prm: next((t for t in tabs + created if t["id"] == prm["tabId"]), None) or
              (_ for _ in ()).throw(ToolError("no tab")))
    return hub, created


def test_session_basics():
    hub, _created = tabs_hub([{"id": 1, "windowId": 9, "url": "https://a.example/", "active": True}])
    s, _ = session(hub)
    assert s.attached and s.extension and not s.headless and s.alive()
    p = s.page_for(s.tabs()[0])
    assert s.page_for({"id": 1, "url": "https://a.example/x"}) is p and p._tab["url"] == "https://a.example/x"
    s.abort("stop")
    assert "cut off: stop" in hub.failed
    s.close()  # the user's own browser stays open


def test_visible_page_is_the_active_tab_of_the_focused_window():
    hub, _ = tabs_hub([{"id": 1, "windowId": 8, "active": True}, {"id": 2, "windowId": 9, "active": False},
                       {"id": 3, "windowId": 9, "active": True}])
    s, _ = session(hub)
    assert s._visible_page().tab_id == 3
    hub.answers["tabs"] = {"tabs": [{"id": 1, "windowId": 8, "active": True}]}  # no focused window reported
    assert s._visible_page().tab_id == 1
    hub.answers["tabs"] = None
    assert s._visible_page() is None


def test_ensure_page_reuses_an_open_page_or_opens_a_tab():
    hub, created = tabs_hub([])
    s, _ = session(hub)
    s.ensure_page()
    assert s.page.tab_id == 50 and len(created) == 1
    s.ensure_page()
    assert len(created) == 1  # still open: kept


def test_tab_for_prefers_the_current_tab_on_that_site_then_any_tab_on_it():
    tabs = [{"id": 1, "url": "https://www.news.example/a"}, {"id": 2, "url": "https://news.example/b"},
            {"id": 3, "url": "https://other.example/"}]
    hub, created = tabs_hub(tabs)
    s, _ = session(hub)
    s.page = s.page_for(tabs[1])
    assert s.tab_for("news.example/c").tab_id == 2
    s.page = s.page_for(tabs[2])
    assert s.tab_for("https://news.example").tab_id == 1
    assert created == []


def test_tab_for_a_new_site_uses_a_blank_tab_or_opens_one():
    tabs = [{"id": 1, "url": "about:blank"}, {"id": 2, "url": "https://other.example/"}]
    hub, created = tabs_hub(tabs)
    s, _ = session(hub)
    s.page = s.page_for(tabs[0])
    assert s.tab_for("https://new.example").tab_id == 1
    s.page = s.page_for(tabs[1])
    assert s.tab_for("https://new.example").tab_id == 50 and len(created) == 1


def test_snapshot_locator_downloads_and_download():
    hub = Hub(downloads=lambda prm: [{"file": "a.zip"}][: prm["limit"]],
              download=lambda prm: {"file": "b.zip", "state": "complete", "timeout": prm["timeout"]})
    hub.answers["run"] = lambda prm: None if prm["fn"] == "snapshot" else hub.run(prm["fn"], prm["args"])
    s, _ = session(hub)
    s.page = s.page_for({"id": 4})
    assert s.snapshot() == []  # no answer means no elements
    assert s.locator("5").id == 5
    hub.missing.add(6)
    with pytest.raises(ToolError, match="element not found"):
        s.locator(6)
    assert s.downloads(limit=1) == [{"file": "a.zip"}]
    assert s.download("https://x.example/b.zip", wait=20) == {"file": "b.zip", "state": "complete", "timeout": 20000}
    assert hub.calls[-1][1] == 30  # waits 10 s longer than the download itself
    assert s.title_of(s.page) == "Site"
    assert s.evaluate(browser.TEXT_JS) == {"fn": "text", "args": []}
