"""Built-in browser panel: the DevTools connection, tab bookkeeping, panel frames and input, and the browser process.
No real browser, socket or process: the DevTools WebSocket, the /json HTTP endpoints, psutil and Popen are fakes."""

from __future__ import annotations

import io
import json
import queue
import subprocess
import sys
import threading
import time
import types
from collections import deque

import pytest

from alice.app import builtin_browser as bbm
from alice.app.builtin_browser import BrowserError

# ----------------------------------------------------------------------------------------------- fake DevTools


class FakeWS:
    """A DevTools WebSocket: every command gets the reply `answer(msg)` returns (None: no reply at all)."""

    def __init__(self, answer=None):
        self.answer = answer or (lambda msg: {"result": {}})
        self.inbox: queue.Queue = queue.Queue()
        self.sent: list[dict] = []
        self.close_error: Exception | None = None

    def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        reply = self.answer(msg)
        if reply is not None:
            self.inbox.put(json.dumps({"id": msg["id"], **reply}))

    def event(self, method, params=None):
        self.inbox.put(json.dumps({"method": method, "params": params or {}}))

    def __iter__(self):
        while True:
            raw = self.inbox.get()
            if raw is None:
                return
            yield raw

    def close(self):
        self.inbox.put(None)
        if self.close_error is not None:
            raise self.close_error


@pytest.fixture
def ws(monkeypatch):
    import websockets.sync.client as wsc

    box: dict = {"ws": FakeWS(), "urls": []}

    def connect(url, **kw):
        box["urls"].append((url, kw))
        return box["ws"]

    monkeypatch.setattr(wsc, "connect", connect)
    return box


def _until(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_page_connection_enables_the_domains_and_returns_results(ws):
    ws["ws"].answer = lambda m: {"result": {"echo": m["method"]}}
    page = bbm.CDPPage("ws://127.0.0.1:9/devtools/page/A")
    assert ws["urls"][0][0] == "ws://127.0.0.1:9/devtools/page/A" and ws["urls"][0][1]["open_timeout"] == 5
    assert [m["method"] for m in ws["ws"].sent] == ["Page.enable", "Runtime.enable", "Log.enable", "Network.enable"]
    assert page.send("Runtime.evaluate", {"expression": "1+1"}) == {"echo": "Runtime.evaluate"}
    assert ws["ws"].sent[-1]["params"] == {"expression": "1+1"}
    ids = [m["id"] for m in ws["ws"].sent]
    assert ids == sorted(set(ids))  # every command has its own id
    page.close()


def test_page_connection_without_enable_and_with_a_missing_domain(ws):
    ws["ws"].answer = lambda m: {"error": {"message": "'Log.enable' wasn't found"}} if m["method"] == "Log.enable" \
        else {"result": {}}
    page = bbm.CDPPage("ws://x")  # an older browser without a domain still gives a working page
    assert len(ws["ws"].sent) == 4 and not page.closed
    ws["ws"] = FakeWS()
    bbm.CDPPage("ws://y", enable=False)
    assert ws["ws"].sent == []


def test_command_errors_and_timeouts_raise_browser_errors(ws):
    page = bbm.CDPPage("ws://x", enable=False)
    ws["ws"].answer = lambda m: {"error": {"message": "Cannot navigate to invalid URL"}}
    with pytest.raises(BrowserError, match="Cannot navigate to invalid URL"):
        page.send("Page.navigate", {"url": "::"})
    ws["ws"].answer = lambda m: {"error": {"code": -32000}}  # no message: the whole error is shown
    with pytest.raises(BrowserError, match="-32000"):
        page.send("Page.reload")
    ws["ws"].answer = lambda m: None
    with pytest.raises(BrowserError, match="Page.captureScreenshot"):
        page.send("Page.captureScreenshot", timeout=0.05)
    assert page._waiting == {}  # the timed-out command doesn't stay waiting
    ws["ws"].answer = lambda m: {}
    assert page.send("Page.bringToFront") == {}


def test_closed_connection_fails_waiting_and_later_commands(ws):
    page = bbm.CDPPage("ws://x", enable=False)
    ws["ws"].answer = lambda m: None
    errors = []

    def waiting():
        try:
            page.send("Page.navigate", {"url": "https://example.com"}, timeout=5)
        except BrowserError as e:
            errors.append(str(e))

    t = threading.Thread(target=waiting)
    t.start()
    assert _until(lambda: page._waiting)
    ws["ws"].close()  # the browser process died
    t.join(5)
    assert errors and page.closed
    with pytest.raises(BrowserError, match="the tab connection closed"):
        page.send("Page.reload")


def test_close_swallows_errors(ws):
    page = bbm.CDPPage("ws://x", enable=False)
    ws["ws"].close_error = RuntimeError("already closed")
    page.close()


def test_events_from_the_socket_are_collected(ws):
    page = bbm.CDPPage("ws://x", enable=False)
    ws["ws"].event("Runtime.consoleAPICalled", {"type": "warning", "args": [{"description": "Deprecated API"}]})
    ws["ws"].event("Page.frameNavigated", {"frame": {"url": "https://example.com/"}})
    assert _until(lambda: len(page.logs) == 2)
    assert [(r["kind"], r["level"], r["text"]) for r in page.logs] == [
        ("console", "warning", "Deprecated API"), ("nav", "info", "https://example.com/")]
    page.close()


def test_event_filtering_and_limits():
    page = object.__new__(bbm.CDPPage)
    page.logs, page._urls = deque(maxlen=bbm.LOG_MAX), {}
    page._event("Log.entryAdded", {"entry": {"level": "error", "text": "CSP blocked", "url": "https://a.test"}})
    page._event("Log.entryAdded", {"entry": {"level": "info", "text": "sıradan"}})
    page._event("Runtime.exceptionThrown", {"exceptionDetails": {"text": "Uncaught", "url": "app.js", "lineNumber": 7}})
    page._event("Runtime.exceptionThrown", {})
    page._event("Network.responseReceived", {"response": {"status": 200, "url": "https://a.test/ok"}})
    page._event("Network.loadingFailed", {"requestId": "9", "errorText": "net::ERR_ABORTED", "canceled": True})
    page._event("Network.loadingFailed", {"requestId": "unknown"})
    page._event("Page.frameNavigated", {"frame": {"url": "https://ads.test/", "parentId": "main"}})  # an iframe
    page._event("Runtime.consoleAPICalled", {"type": "error", "args": [{"value": "x" * 5000}]})
    rows = list(page.logs)
    assert rows[0] == {"t": rows[0]["t"], "kind": "log", "level": "error", "text": "CSP blocked", "url": "https://a.test"}
    assert rows[1]["text"] == "Uncaught" and rows[1]["line"] == 7 and rows[1]["url"] == "app.js"
    assert rows[2]["kind"] == "exception" and rows[2]["text"]  # no details: a placeholder text
    assert rows[3]["kind"] == "network" and rows[3]["text"].endswith(" ")  # unknown request: no URL to show
    assert len(rows[4]["text"]) == 1000 and len(rows) == 5
    for i in range(2001):  # request URLs are forgotten in bulk so the map can't grow without end
        page._event("Network.requestWillBeSent", {"requestId": str(i), "request": {"url": f"https://a.test/{i}"}})
    assert page._urls == {}
    for i in range(bbm.LOG_MAX + 10):
        page._event("Page.frameNavigated", {"frame": {"url": f"https://a.test/{i}"}})
    assert len(page.logs) == bbm.LOG_MAX and page.logs[-1]["text"] == f"https://a.test/{bbm.LOG_MAX + 9}"


# ------------------------------------------------------------------------------------------ fake browser + tabs


class FakeDevTools:
    """The browser's /json HTTP endpoints."""

    def __init__(self, tabs=None):
        self.tabs = list(tabs or [])
        self.requests: list[tuple[str, str]] = []
        self.next_id = 100
        self.down = False

    def tab(self, tid, url="about:blank", title="", type_="page"):
        return {"id": tid, "url": url, "title": title, "type": type_, "webSocketDebuggerUrl": f"ws://dt/{tid}"}

    def __call__(self, path, method="GET"):
        self.requests.append((method, path))
        if self.down:
            raise OSError("connection refused")
        if path == "/json/version":
            return {"Browser": "HeadlessChrome/131"}
        if path == "/json/list":
            return [dict(t) for t in self.tabs]
        if path.startswith("/json/new?"):
            self.next_id += 1
            t = self.tab(f"T{self.next_id}", path.split("?", 1)[1])
            self.tabs.insert(0, t)
            return t
        if path.startswith("/json/activate/"):
            return {}
        if path.startswith("/json/close/"):
            tid = path.rsplit("/", 1)[1]
            self.tabs = [t for t in self.tabs if t["id"] != tid]
            return {}
        raise AssertionError(path)


class FakePage:
    """A CDPPage: records commands; `replies` maps a method to its result or to an exception to raise."""

    made: list["FakePage"] = []

    def __init__(self, ws_url, enable=True):
        self.ws_url, self.enable = ws_url, enable
        self.sent: list[tuple[str, dict, float]] = []
        self.replies: dict = {}
        self.closed = False
        self.logs: deque = deque(maxlen=bbm.LOG_MAX)
        FakePage.made.append(self)

    def send(self, method, params=None, timeout=15.0):
        self.sent.append((method, params or {}, timeout))
        r = self.replies.get(method, {})
        if isinstance(r, Exception):
            raise r
        return r(params) if callable(r) else r

    def close(self):
        self.closed = True


class FakeProc:
    def __init__(self, exits_on_terminate=True):
        self.code = None
        self.calls: list[str] = []
        self.exits_on_terminate = exits_on_terminate

    def poll(self):
        return self.code

    def terminate(self):
        self.calls.append("terminate")
        if self.exits_on_terminate:
            self.code = 0

    def kill(self):
        self.calls.append("kill")
        self.code = -9

    def wait(self, timeout=None):
        self.calls.append("wait")
        if self.code is None:
            raise subprocess.TimeoutExpired("chrome", timeout)
        return self.code


@pytest.fixture
def browser(monkeypatch, tmp_path):
    FakePage.made = []
    monkeypatch.setattr(bbm, "CDPPage", FakePage)
    dt = FakeDevTools([FakeDevTools().tab("A", "https://a.test/", "A sayfası"),
                       FakeDevTools().tab("B", "https://b.test/", ""),
                       FakeDevTools().tab("W", "https://a.test/sw.js", "worker", "service_worker")])
    b = bbm.BuiltinBrowser(tmp_path / "profile")
    b.proc = FakeProc()
    b.port = 9222
    monkeypatch.setattr(b, "_http", dt)
    return b, dt


def test_tabs_lists_only_pages_and_none_when_the_browser_is_not_running(browser):
    b, dt = browser
    assert b.tabs() == [
        {"id": "A", "title": "A sayfası", "url": "https://a.test/", "ws": "ws://dt/A"},
        {"id": "B", "title": "https://b.test/", "url": "https://b.test/", "ws": "ws://dt/B"},  # no title: the URL
    ]
    b.proc.code = 0
    assert b.tabs() == [] and not b.running()


def test_current_tab_follows_the_pick_and_opens_a_blank_one_when_none(browser):
    b, dt = browser
    assert b.current()["id"] == "A"  # nothing picked: the most recently active one
    b.select("B")
    assert b.target == "B" and ("GET", "/json/activate/B") in dt.requests and b.current()["id"] == "B"
    b.target = "gone"
    assert b.current()["id"] == "A"  # a picked tab that no longer exists
    dt.tabs = []
    t = b.current()
    assert ("PUT", "/json/new?about:blank") in dt.requests and t["url"] == "about:blank"


def test_select_keeps_the_pick_when_activation_fails(browser):
    b, dt = browser
    dt.down = True
    b.select("B")
    assert b.target == "B"


@pytest.mark.parametrize("raw,path", [
    ("example.com/a b", "/json/new?https://www.google.com/search?q=example.com%2Fa%2Bb"),  # a search
    ("https://x.test/?q=1&r=2#top", "/json/new?https://x.test/?q=1&r=2#top"),
    ("", "/json/new?about:blank"),
    ("localhost:3000", "/json/new?http://localhost:3000"),
])
def test_new_tab_normalizes_and_quotes_the_address(browser, raw, path):
    b, dt = browser
    b.new_tab(raw)
    assert dt.requests[-1] == ("PUT", path)
    assert b.target == dt.tabs[0]["id"] and b.current()["id"] == dt.tabs[0]["id"]


def test_closing_tabs_and_the_active_tab_after_a_close(browser):
    b, dt = browser
    b.select("B")
    b.close_tab("A")  # another tab: the pick stays
    assert b.target == "B" and [t["id"] for t in b.tabs()] == ["B"]
    b.close_tab("B")  # the picked tab: the pick is cleared
    assert b.target == "" and b.tabs() == []
    assert b.current()["url"] == "about:blank"  # the next use opens a blank tab


def test_page_connections_are_reused_reopened_and_dropped_with_their_tab(browser):
    b, dt = browser
    b.start = lambda: None
    conn, tab = b.page()
    assert tab["id"] == "A" and conn.ws_url == "ws://dt/A" and b.page()[0] is conn
    conn.closed = True  # the tab's connection broke
    again, _tab = b.page()
    assert again is not conn and again.ws_url == "ws://dt/A"
    b.select("B")
    conn_b, _tab = b.page()
    assert set(b._pages) == {"A", "B"}
    b.close_tab("A")
    b.page()
    assert set(b._pages) == {"B"} and again.closed and not conn_b.closed


# --------------------------------------------------------------------------------------------- frames and input


@pytest.fixture
def page(browser):
    b, dt = browser
    b.start = lambda: None
    conn, _tab = b.page()
    return b, conn


def test_frame_emulates_the_panel_size_once_and_clamps_it(page):
    b, conn = page
    conn.replies = {"Page.captureScreenshot": {"data": "SlBH"},
                    "Page.getLayoutMetrics": {"cssVisualViewport": {"clientWidth": 760, "clientHeight": 590}}}
    f = b.frame(quality=40, width=760, height=590)
    assert f == {"ok": True, "b64": "SlBH", "url": "https://a.test/", "title": "A sayfası", "tab": "A", "w": 760,
                 "h": 590}
    assert conn.sent[0] == ("Emulation.setDeviceMetricsOverride",
                            {"width": 760, "height": 590, "deviceScaleFactor": 1, "mobile": False}, 5)
    assert conn.sent[1][:2] == ("Page.captureScreenshot", {"format": "jpeg", "quality": 40})
    b.frame(width=760, height=590)
    assert [m for m, *_ in conn.sent].count("Emulation.setDeviceMetricsOverride") == 1  # not relaid out every frame
    b.frame(width=10, height=99999)
    assert conn.sent[-3][1]["width"] == 320 and conn.sent[-3][1]["height"] == 2160
    b.frame(width=99999, height=1)
    assert conn.sent[-3][1]["width"] == 3840 and conn.sent[-3][1]["height"] == 240


def test_frame_without_a_size_or_metrics_uses_the_window_size(page):
    b, conn = page
    conn.replies = {"Page.getLayoutMetrics": {"cssLayoutViewport": {"clientWidth": 1000}}}
    f = b.frame()
    assert f["b64"] == "" and f["w"] == 1000 and f["h"] == bbm.VIEWPORT[1]
    assert all(m != "Emulation.setDeviceMetricsOverride" for m, *_ in conn.sent)
    conn.replies = {"Page.getLayoutMetrics": {}}
    assert (b.frame()["w"], b.frame()["h"]) == bbm.VIEWPORT


def test_frame_on_an_old_browser_without_emulation_still_works(page):
    b, conn = page
    conn.replies = {"Emulation.setDeviceMetricsOverride": BrowserError("not found")}
    assert b.frame(width=800, height=600)["ok"] and b._vp is None
    b.frame(width=800, height=600)
    assert [m for m, *_ in conn.sent].count("Emulation.setDeviceMetricsOverride") == 2  # tried again


def test_agent_screenshot_drops_the_panel_size_first(page):
    b, conn = page
    conn.replies = {"Page.captureScreenshot": lambda p: {"data": "UE5H" if p["format"] == "png" else "x"}}
    b.frame(width=800, height=600)
    assert b.screenshot_png() == "UE5H" and b._vp is None
    assert [m for m, *_ in conn.sent][-2:] == ["Emulation.clearDeviceMetricsOverride", "Page.captureScreenshot"]
    n = len(conn.sent)
    b.screenshot_png()  # no panel size set: nothing to clear
    assert [m for m, *_ in conn.sent[n:]] == ["Page.captureScreenshot"]
    b.frame(width=800, height=600)
    conn.replies["Emulation.clearDeviceMetricsOverride"] = BrowserError("connection closed")
    b.screenshot_png()
    assert b._vp is None  # the next frame sets the panel size again


def test_click_scroll_type_and_keys_send_devtools_input(page):
    b, conn = page
    b.click(10, 20)
    b.click(5, 6, button="right", count=2)
    b.scroll(1, 2, -120)
    b.type_text("merhaba")
    b.key("Enter")
    b.key("ArrowLeft", modifiers=8)
    sent = [(m, p) for m, p, _t in conn.sent]
    assert sent[:3] == [
        ("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 10, "y": 20}),
        ("Input.dispatchMouseEvent", {"type": "mousePressed", "x": 10, "y": 20, "button": "left", "clickCount": 1}),
        ("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": 10, "y": 20, "button": "left", "clickCount": 1}),
    ]
    assert sent[4][1]["button"] == "right" and sent[4][1]["clickCount"] == 2
    assert sent[6] == ("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 1, "y": 2, "deltaX": 0, "deltaY": -120})
    assert sent[7] == ("Input.insertText", {"text": "merhaba"})
    assert sent[8][1] == {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
                          "modifiers": 0, "text": "\r"}
    assert sent[9][1]["type"] == "keyUp" and sent[9][1]["windowsVirtualKeyCode"] == 13
    assert sent[10][1] == {"type": "rawKeyDown", "key": "ArrowLeft", "code": "ArrowLeft", "windowsVirtualKeyCode": 37,
                           "modifiers": 8}
    with pytest.raises(BrowserError, match="unknown key: F13"):
        b.key("F13")


@pytest.mark.parametrize("raw,url", [
    ("example.com", "https://example.com"),
    ("  ", "about:blank"),
    ("file:///tmp/a.html", "file:///tmp/a.html"),  # local files are passed through, not blocked
    ("data:text/html,hi", "data:text/html,hi"),
    ("javascript:alert(1)", "http://javascript:alert(1)"),  # not run as script: it becomes a host name
    ("127.0.0.1:8000/x", "http://127.0.0.1:8000/x"),
    ("intranet:8080", "http://intranet:8080"),
    ("nasıl yapılır", "https://www.google.com/search?q=nas%C4%B1l+yap%C4%B1l%C4%B1r"),
])
def test_navigate_sends_the_fixed_address(page, raw, url):
    b, conn = page
    assert b.navigate(raw) == url
    assert conn.sent[-1] == ("Page.navigate", {"url": url}, 30)


def test_failed_navigation_reaches_the_caller(page):
    b, conn = page
    conn.replies = {"Page.navigate": BrowserError("net::ERR_NAME_NOT_RESOLVED")}
    with pytest.raises(BrowserError, match="ERR_NAME_NOT_RESOLVED"):
        b.navigate("yok.invalid")


def test_history_steps(page):
    b, conn = page
    b.history("back")
    b.history("forward")
    b.history("reload")
    assert [(m, p) for m, p, _t in conn.sent] == [("Runtime.evaluate", {"expression": "history.back()"}),
                                                   ("Runtime.evaluate", {"expression": "history.forward()"}),
                                                   ("Page.reload", {})]


def test_wait_load_until_complete_busy_or_timeout(page, monkeypatch):
    b, conn = page
    states = iter([BrowserError("navigating"), {"result": {"value": "loading"}}, {"result": {"value": "complete"}}])

    def ready(params):
        r = next(states)
        if isinstance(r, Exception):
            raise r
        return r

    conn.replies = {"Runtime.evaluate": ready}
    naps = []
    monkeypatch.setattr(bbm.time, "sleep", naps.append)
    assert b.wait_load() is True and naps == [0.3, 0.3]
    clock = iter([0.0, 0.0, 99.0])
    monkeypatch.setattr(bbm.time, "monotonic", lambda: next(clock))
    conn.replies = {"Runtime.evaluate": {"result": {"value": "interactive"}}}
    assert b.wait_load(timeout=1) is False


def test_logs_since_and_errors_only(page):
    b, conn = page
    conn.logs.extend([{"t": 1.0, "level": "error", "text": "old"}, {"t": 5.0, "level": "info", "text": "nav"},
                      {"t": 6.0, "level": "warning", "text": "warn"}])
    assert [r["text"] for r in b.logs()] == ["old", "warn"]
    assert [r["text"] for r in b.logs(since=2.0)] == ["warn"]
    assert [r["text"] for r in b.logs(since=2.0, errors_only=False)] == ["nav", "warn"]


# ---------------------------------------------------------------------------------------------- the process


def test_endpoint_starts_the_browser(browser):
    b, dt = browser
    started = []
    b.start = lambda: started.append(True)
    assert b.endpoint == "http://127.0.0.1:9222" and started


def test_start_does_nothing_while_running_and_needs_a_chromium(browser, monkeypatch):
    b, dt = browser
    monkeypatch.setattr(bbm, "find_chromium", lambda: pytest.fail("not looked up while running"))
    b.start()
    b.proc.code = 0
    monkeypatch.setattr(bbm, "find_chromium", lambda: None)
    with pytest.raises(BrowserError, match="No Chromium-based browser found"):
        b.start()
    assert not b.profile.exists()


def _starting(b, monkeypatch, renders):
    monkeypatch.setattr(bbm, "find_chromium", lambda: "/opt/chrome")
    monkeypatch.setattr(b, "_adopt_orphan", lambda: False)
    launches, kills = [], []

    def launch(exe):
        launches.append((exe, b.no_sandbox))
        b.proc = FakeProc()

    monkeypatch.setattr(b, "_launch", launch)
    monkeypatch.setattr(b, "_kill", lambda: kills.append(True))
    answers = iter(renders)
    monkeypatch.setattr(b, "_renders", lambda: next(answers))
    b.proc = None
    return launches, kills


def test_start_launches_once_when_the_page_renders(browser, monkeypatch):
    b, dt = browser
    launches, kills = _starting(b, monkeypatch, [True, True])
    b.start()
    assert launches == [("/opt/chrome", False)] and not kills and b.profile.is_dir()


def test_start_retries_without_the_sandbox_when_the_page_does_not_render(browser, monkeypatch):
    b, dt = browser
    launches, kills = _starting(b, monkeypatch, [False, True])
    b.start()
    assert launches == [("/opt/chrome", False), ("/opt/chrome", True)] and len(kills) == 1 and b.no_sandbox


def test_start_gives_up_when_the_page_never_renders(browser, monkeypatch):
    b, dt = browser
    launches, kills = _starting(b, monkeypatch, [False, False])
    with pytest.raises(BrowserError, match="can't draw the page"):
        b.start()
    assert len(launches) == 2 and len(kills) == 2  # no browser is left behind


def test_start_reuses_a_browser_left_from_an_earlier_run(browser, monkeypatch):
    b, dt = browser
    monkeypatch.setattr(bbm, "find_chromium", lambda: "/opt/chrome")
    monkeypatch.setattr(b, "_launch", lambda exe: pytest.fail("no new browser while the old one answers"))
    killed = []
    monkeypatch.setattr(bbm, "_headless_browsers", lambda profile: [(9301, 11), (9302, 12)])
    monkeypatch.setattr(bbm, "_kill_tree", killed.append)
    monkeypatch.setattr(bbm, "_pid_alive", lambda pid: pid == 12)

    def http(path, method="GET"):
        if b.port == 9301:
            raise OSError("refused")  # a dead shell holding the profile
        return {}

    monkeypatch.setattr(b, "_http", http)
    b.proc = None
    b.start()
    assert killed == [11] and b.attached_pid == 12 and b.port == 9302 and b.running()


def test_launch_flags_and_waiting_for_the_devtools_port(browser, monkeypatch):
    b, dt = browser
    seen = []
    monkeypatch.setattr(bbm.subprocess, "Popen", lambda args, **kw: seen.append((args, kw)) or FakeProc())
    monkeypatch.setattr(bbm, "_free_port", lambda: 9555)
    monkeypatch.setenv("ALICE_BROWSER_FLAGS", "--lang=tr --mute-audio")
    calls = iter([OSError("not yet"), {}])

    def http(path, method="GET"):
        r = next(calls)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(b, "_http", http)
    monkeypatch.setattr(bbm.time, "sleep", lambda s: None)
    b.no_sandbox = True
    b._launch("/opt/chrome")
    args, kw = seen[0]
    assert args[0] == "/opt/chrome" and args[-1] == "about:blank" and b.port == 9555
    assert "--remote-debugging-port=9555" in args and f"--user-data-dir={b.profile}" in args
    assert {"--headless=new", "--no-sandbox", "--disable-gpu", "--lang=tr", "--mute-audio"} <= set(args)
    assert kw["stdin"] is subprocess.DEVNULL and kw["stdout"] is subprocess.DEVNULL


def test_launch_gives_up_when_the_devtools_port_never_answers(browser, monkeypatch):
    b, dt = browser
    proc = FakeProc()
    monkeypatch.setattr(bbm.subprocess, "Popen", lambda args, **kw: proc)
    monkeypatch.setattr(bbm, "_free_port", lambda: 9556)
    dt.down = True
    clock = iter([0.0, 1.0, 20.0])
    monkeypatch.setattr(bbm.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(bbm.time, "sleep", lambda s: None)
    with pytest.raises(BrowserError, match="did not open"):
        b._launch("/opt/chrome")
    assert proc.calls[:2] == ["kill", "wait"] and b.proc is None


def test_renders_checks_a_small_expression(browser, monkeypatch):
    b, dt = browser

    class Evaluating(FakePage):
        def __init__(self, ws_url, enable=True):
            super().__init__(ws_url, enable)
            self.replies = {"Runtime.evaluate": {"result": {"value": 2}}}

    monkeypatch.setattr(bbm, "CDPPage", Evaluating)
    assert b._renders() is True
    made = FakePage.made[-1]
    assert made.ws_url == "ws://dt/A" and made.enable is False and made.closed
    assert made.sent == [("Runtime.evaluate", {"expression": "1+1", "returnByValue": True}, 5)]


def test_renders_is_false_without_tabs_or_a_working_page(browser, monkeypatch):
    b, dt = browser
    dt.tabs = [dt.tab("W", type_="service_worker")]
    assert b._renders() is False
    dt.tabs = [dt.tab("A")]

    class Hung(FakePage):
        def send(self, method, params=None, timeout=15.0):
            raise BrowserError("Runtime.evaluate did not answer")

    monkeypatch.setattr(bbm, "CDPPage", Hung)
    assert b._renders() is False
    monkeypatch.setattr(bbm, "CDPPage", lambda *a, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
    assert b._renders() is False
    dt.tabs = [{"id": "X", "type": "page"}]  # no WebSocket URL
    monkeypatch.setattr(bbm, "CDPPage", FakePage)
    assert b._renders() is False
    dt.down = True
    assert b._renders() is False


def test_stop_closes_tabs_ends_the_process_and_forgets_the_panel_size(browser, monkeypatch):
    b, dt = browser
    b.start = lambda: None
    conn, _tab = b.page()
    b._vp = ("A", (800, 600))
    proc = b.proc
    b.stop()
    assert conn.closed and b._pages == {} and proc.calls == ["terminate", "wait"] and b.proc is None
    assert b._vp is None and not b.running()
    stubborn = b.proc = FakeProc(exits_on_terminate=False)  # doesn't exit within 5 s: killed
    killed = []
    monkeypatch.setattr(bbm, "_kill_tree", killed.append)
    b.attached_pid = 42
    b.stop()
    assert stubborn.calls == ["terminate", "wait", "kill"] and killed == [42] and b.attached_pid == 0
    b.stop()  # nothing left: nothing happens


def test_kill_ends_our_process_and_an_adopted_one(browser, monkeypatch):
    b, dt = browser
    proc = b.proc
    killed = []
    monkeypatch.setattr(bbm, "_kill_tree", killed.append)
    b.attached_pid = 7
    b._kill()
    assert proc.calls == ["kill", "wait"] and b.proc is None and killed == [7] and b.attached_pid == 0

    class Slow(FakeProc):
        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("chrome", timeout)

    b.proc = Slow()
    b._kill()
    assert b.proc is None
    b._kill()  # nothing to do


def test_http_reads_json_and_ignores_other_bodies(monkeypatch, tmp_path):
    b = bbm.BuiltinBrowser(tmp_path / "p")
    b.port = 9333
    seen = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    bodies = iter([b' [{"id": "A"}]', b'{"Browser": "x"}', b"Target is closing"])

    def urlopen(req, timeout):
        seen.append((req.full_url, req.get_method(), timeout))
        return Resp(next(bodies))

    monkeypatch.setattr(bbm.urllib.request, "urlopen", urlopen)
    assert b._http("/json/list") == [{"id": "A"}]
    assert b._http("/json/new?about:blank", "PUT") == {"Browser": "x"}
    assert b._http("/json/close/A") == {}
    assert seen[0] == ("http://127.0.0.1:9333/json/list", "GET", 3) and seen[1][1] == "PUT"


def test_default_profile_lives_under_alice_home():
    b = bbm.BuiltinBrowser()
    assert b.profile == bbm.alice_home() / "builtin-browser" and b.port == 0 and not b.running()


def test_b64_size():
    assert bbm.b64_size("") == 0 and bbm.b64_size("UE5H") == 3


# ---------------------------------------------------------------------------------- finding a browser, psutil


def _fake_psutil(monkeypatch, procs=(), alive=True, status="running", children=(), kill_error=None):
    mod = types.ModuleType("psutil")
    mod.STATUS_ZOMBIE = "zombie"
    killed: list = []

    class P:
        def __init__(self, info):
            self.info = info

    class Proc:
        def __init__(self, pid):
            self.pid = pid

        def status(self):
            return status

        def children(self, recursive=False):
            return [Child(c) for c in children]

        def kill(self):
            if kill_error:
                raise kill_error
            killed.append(self.pid)

        def wait(self, timeout=None):
            killed.append(("wait", self.pid))

    class Child:
        def __init__(self, pid):
            self.pid = pid

        def kill(self):
            if self.pid < 0:
                raise RuntimeError("gone")
            killed.append(self.pid)

    mod.process_iter = lambda attrs: [p if isinstance(p, P) else P(p) for p in procs]
    mod.pid_exists = lambda pid: alive
    mod.Process = Proc
    monkeypatch.setitem(sys.modules, "psutil", mod)
    return killed


def test_headless_browsers_with_this_profile_are_found(monkeypatch, tmp_path):
    profile = tmp_path / "Profile"
    want = str(profile.resolve())

    class Vanishing:
        @property
        def info(self):
            raise RuntimeError("process gone")

    _fake_psutil(monkeypatch, procs=[
        {"pid": 1, "name": "msedge.exe", "cmdline": ["msedge.exe", "--headless=new", f"--user-data-dir={want}",
                                                     '--remote-debugging-port="9401"']},
        {"pid": 2, "name": "chrome.exe", "cmdline": ["chrome.exe", f"--user-data-dir={want}",
                                                     "--remote-debugging-port=9402"]},  # visible: not ours
        {"pid": 3, "name": "chrome.exe", "cmdline": ["chrome.exe", "--headless", "--user-data-dir=C:/other",
                                                     "--remote-debugging-port=9403"]},
        {"pid": 4, "name": "notepad.exe", "cmdline": ["notepad.exe"]},
        {"pid": 5, "name": "Chromium.exe", "cmdline": ["chromium.exe", "--headless", f"--user-data-dir={want.upper()}"]},
        {"pid": 6, "name": None, "cmdline": None},
        Vanishing(),
    ])
    assert bbm._headless_browsers(profile) == [(9401, 1)]  # pid 5 matches but has no debugging port


def test_headless_browsers_without_psutil(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert bbm._headless_browsers(tmp_path) == []
    assert bbm._pid_alive(1) is False
    bbm._kill_tree(1)  # nothing to do, no error


def test_pid_alive_and_kill_tree(monkeypatch):
    killed = _fake_psutil(monkeypatch, children=[21, -1, 22])
    assert bbm._pid_alive(20) is True
    bbm._kill_tree(20)
    assert killed == [21, 22, 20, ("wait", 20)]  # children first; a vanished child doesn't stop it
    _fake_psutil(monkeypatch, status="zombie")
    assert bbm._pid_alive(20) is False
    _fake_psutil(monkeypatch, alive=False)
    assert bbm._pid_alive(20) is False
    _fake_psutil(monkeypatch, kill_error=PermissionError("denied"))
    bbm._kill_tree(20)


def _no_default_browser(monkeypatch, is_chromium=lambda path: True, default=None):
    from alice.tools import browser as br

    monkeypatch.setattr(br, "default_browser_exe", lambda: default)
    monkeypatch.setattr(br, "is_chromium", is_chromium)


def test_find_chromium_prefers_alice_chromium(monkeypatch, tmp_path):
    exe = tmp_path / "my-chrome"
    exe.write_text("")
    monkeypatch.setenv("ALICE_CHROMIUM", str(exe))
    _no_default_browser(monkeypatch)
    assert bbm.find_chromium() == str(exe)


def test_find_chromium_on_windows_looks_for_edge_then_chrome(monkeypatch, tmp_path):
    monkeypatch.setattr(bbm.sys, "platform", "win32")
    monkeypatch.delenv("ALICE_CHROMIUM", raising=False)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "x86"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    looked: list[str] = []

    def is_file(self):  # only Chrome under LOCALAPPDATA is installed
        looked.append(str(self))
        return str(self).startswith(str(tmp_path / "local")) and str(self).endswith("chrome.exe")

    monkeypatch.setattr(bbm.Path, "is_file", is_file)
    _no_default_browser(monkeypatch)
    found = bbm.find_chromium()
    assert found is not None and found.startswith(str(tmp_path / "local")) and found.endswith("chrome.exe")
    assert "msedge.exe" in looked[0]  # Edge is tried first
    assert all("chromium-browser" not in p for p in looked)  # no Linux names on Windows


def test_find_chromium_elsewhere_uses_the_path_and_the_default_browser(monkeypatch, tmp_path):
    monkeypatch.setattr(bbm.sys, "platform", "linux")
    monkeypatch.delenv("ALICE_CHROMIUM", raising=False)
    import shutil

    asked: list[str] = []
    monkeypatch.setattr(shutil, "which", lambda name: asked.append(name) or None)
    firefox = tmp_path / "firefox"
    firefox.write_text("")
    _no_default_browser(monkeypatch, is_chromium=lambda path: "firefox" not in path, default=str(firefox))
    assert bbm.find_chromium() is None  # the default browser isn't Chromium-based
    assert asked == ["chromium", "chromium-browser", "google-chrome", "microsoft-edge"]
    brave = tmp_path / "brave"
    brave.write_text("")
    _no_default_browser(monkeypatch, default=str(brave))
    assert bbm.find_chromium() == str(brave)
