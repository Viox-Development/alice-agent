"""The stealth renderer (alice/tools/stealth.py): launch flags, the DevTools conversation for one page, network-quiet
waits, challenge pages, scrolling, errors and shutdown. No browser is started: Popen, the /json endpoints, the
DevTools WebSocket and the clock are fakes."""

from __future__ import annotations

import json
import subprocess
from collections import deque
from types import SimpleNamespace as NS

import pytest

from alice.tools import stealth

# conftest replaces these for every test so nothing starts a browser; the tests here put the real ones back.
REAL_RENDER, REAL_AVAILABLE = stealth.render, stealth.available
EDGE_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/133.0.0.0 "
           "Safari/537.36 Edg/133.0.0.0")


class Clock:
    """time for the module: monotonic and time move only when something waits."""

    def __init__(self):
        self.t = 1000.0
        self.slept: list = []

    def monotonic(self):
        return self.t

    def time(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class FakeWS:
    """A DevTools tab socket. `results` maps a method to its result (a dict, a callable taking params, or
    {"error": ...}); `events` maps a method to the events sent just before its reply. An empty queue waits out the
    timeout on the fake clock and raises TimeoutError, like websockets does."""

    def __init__(self, clock, results=None, events=None, silent=()):
        self.clock = clock
        self.results = results or {}
        self.events = events or {}
        self.silent = set(silent)
        self.inbox: deque = deque()
        self.sent: list = []
        self.closed = False

    def send(self, raw):
        msg = json.loads(raw)
        self.sent.append((msg["method"], msg["params"]))
        for ev in self.events.get(msg["method"], []):
            self.inbox.append(json.dumps(ev))
        if msg["method"] in self.silent:
            return
        res = self.results.get(msg["method"], {})
        if callable(res):
            res = res(msg["params"])
        if isinstance(res, dict) and "error" in res:
            self.inbox.append(json.dumps({"id": msg["id"], "error": res["error"]}))
        else:
            self.inbox.append(json.dumps({"id": msg["id"], "result": res}))

    def recv(self, timeout=None):
        if self.inbox:
            return self.inbox.popleft()
        self.clock.t += timeout or 0
        raise TimeoutError

    def close(self):
        self.closed = True

    def methods(self):
        return [m for m, _p in self.sent]


class Proc:
    def __init__(self, alive=True, hang=False):
        self.alive, self.hang = alive, hang
        self.calls: list = []

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.calls.append("terminate")
        if not self.hang:
            self.alive = False

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        if self.alive:
            raise subprocess.TimeoutExpired("chrome", timeout)

    def kill(self):
        self.calls.append("kill")
        self.alive = False


def page_results(pages, scroll=None):
    """Runtime.evaluate answers: READ_JS returns the next page from `pages` (the last one repeats), SCROLL_JS the next
    [bottom, height] pair from `scroll`."""
    pages, scroll = deque(pages), deque(scroll or [[900, 900]])

    def evaluate(params):
        if params["expression"] == stealth.READ_JS:
            value = pages.popleft() if len(pages) > 1 else pages[0]
        elif params["expression"] == stealth.SCROLL_JS:
            value = scroll.popleft() if len(scroll) > 1 else scroll[0]
        else:
            raise AssertionError(params["expression"])
        return {"result": {"value": value}}

    worlds = iter(range(7, 100))
    return {"Page.getFrameTree": {"frameTree": {"frame": {"id": "F1"}}},
            "Page.createIsolatedWorld": lambda p: {"executionContextId": next(worlds)},
            "Runtime.evaluate": evaluate}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """A running renderer with an Edge user agent; returns a namespace to install the tab's socket."""
    clock = Clock()
    monkeypatch.setattr(stealth, "time", NS(monotonic=clock.monotonic, time=clock.time, sleep=clock.sleep))
    monkeypatch.setattr(stealth, "render", REAL_RENDER)
    monkeypatch.setattr(stealth, "available", REAL_AVAILABLE)
    monkeypatch.setattr(stealth, "_proc", Proc())
    monkeypatch.setattr(stealth, "_port", 9555)
    monkeypatch.setattr(stealth, "_ua", EDGE_UA.replace("HeadlessChrome", "Chrome"))
    monkeypatch.setattr(stealth, "_last_used", 0.0)
    http: list = []
    state = NS(clock=clock, http=http, ws=None, close_error=None)

    def fake_http(path, method="GET"):
        http.append((path, method))
        if path.startswith("/json/new"):
            return {"id": "T1", "webSocketDebuggerUrl": "ws://127.0.0.1:9555/devtools/page/T1"}
        if path.startswith("/json/close") and state.close_error:
            raise state.close_error
        return {}

    monkeypatch.setattr(stealth, "_http", fake_http)
    import websockets.sync.client as wsc

    def connect(url, **kw):
        state.connected = (url, kw)
        return state.ws

    monkeypatch.setattr(wsc, "connect", connect)

    def install(results=None, events=None, silent=()):
        state.ws = FakeWS(clock, results, events, silent)
        return state.ws

    state.install = install
    return state


PAGE = {"html": "<html><body>" + "real content " * 60 + "</body></html>", "title": "Haber", "url": "https://x.test/a",
        "text": 780}


# --------------------------------------------------------------------------------------------- one page


def test_a_page_is_rendered_with_the_hidden_automation_and_the_real_user_agent(env):
    ws = env.install(page_results([PAGE]))
    out = stealth.render("https://x.test/a", scroll=False)
    assert out == {"status": 200, "url": "https://x.test/a", "title": "Haber", "html": PAGE["html"]}
    methods = ws.methods()
    assert methods[:7] == ["Network.enable", "Network.setUserAgentOverride", "Page.enable",
                           "Page.addScriptToEvaluateOnNewDocument", "Emulation.setDeviceMetricsOverride",
                           "Page.getFrameTree", "Page.navigate"]
    # patchright: the runtime and console domains are never switched on; page code runs in an isolated world.
    assert "Runtime.enable" not in methods and "Console.enable" not in methods
    sent = dict(ws.sent)
    ua = sent["Network.setUserAgentOverride"]
    assert "HeadlessChrome" not in ua["userAgent"] and ua["platform"] == "Win32"
    assert ua["acceptLanguage"] == "tr-TR,tr,en-US,en"
    meta = ua["userAgentMetadata"]
    assert [b["brand"] for b in meta["brands"]] == ["Chromium", "Microsoft Edge", "Not.A/Brand"]
    assert meta["brands"][0]["version"] == "133" and meta["platform"] == "Windows" and not meta["mobile"]
    script = sent["Page.addScriptToEvaluateOnNewDocument"]["source"]
    assert "__LANGS__" not in script and "__PLATFORM__" not in script and '["tr-TR", "tr", "en-US", "en"]' in script
    assert '"Win32"' in script
    assert sent["Emulation.setDeviceMetricsOverride"]["width"] == stealth.VIEWPORT[0]
    assert sent["Page.navigate"] == {"url": "https://x.test/a"}
    world = sent["Page.createIsolatedWorld"]
    assert world["frameId"] == "F1" and world["worldName"] == "alice" and world["grantUniveralAccess"] is False
    ev = sent["Runtime.evaluate"]
    assert ev["contextId"] == 7 and ev["returnByValue"] and ev["awaitPromise"]
    # The tab is closed afterwards, socket and target both, and the last use is recorded for the idle shutdown.
    assert ws.closed and ("/json/close/T1", "GET") in env.http and ("/json/new?about:blank", "PUT") in env.http
    assert stealth._last_used == env.clock.t
    assert env.connected[0].endswith("/T1") and env.connected[1]["max_size"] == 64 * 2**20


@pytest.mark.parametrize("ua,platform,meta_platform,brand,major", [
    ("Mozilla/5.0 (Windows NT 10.0) Chrome/131.0 Safari/537.36", "Win32", "Windows", "Google Chrome", "131"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Chrome/128.0", "MacIntel", "macOS", "Google Chrome", "128"),
    ("Mozilla/5.0 (X11; Linux x86_64) Chrome/120.0 Edg/120.0", "Linux x86_64", "Linux", "Microsoft Edge", "120"),
    ("", "Linux x86_64", "Linux", "Google Chrome", "131"),  # no version in the UA: a recent default
])
def test_platform_and_brands_follow_the_browser(env, monkeypatch, ua, platform, meta_platform, brand, major):
    monkeypatch.setattr(stealth, "_ua", ua)
    ws = env.install(page_results([PAGE]))
    stealth.render("https://x.test/", scroll=False)
    over = dict(ws.sent)["Network.setUserAgentOverride"]
    assert over["platform"] == platform and over["userAgentMetadata"]["platform"] == meta_platform
    brands = over["userAgentMetadata"]["brands"]
    assert brands[1] == {"brand": brand, "version": major} and brands[0]["version"] == major
    assert stealth._platform(ua) == platform


def test_the_renderer_is_started_when_it_is_not_running(env, monkeypatch):
    monkeypatch.setattr(stealth, "_proc", None)
    started = []
    monkeypatch.setattr(stealth, "_launch", lambda: started.append(True) or setattr(stealth, "_proc", Proc()))
    env.install(page_results([PAGE]))
    stealth.render("https://x.test/a", scroll=False)
    assert started == [True]
    stealth.render("https://x.test/a", scroll=False)
    assert started == [True]  # still running: reused


def test_the_main_document_status_is_reported(env):
    events = {"Page.navigate": [
        {"method": "Network.requestWillBeSent", "params": {"requestId": "r1", "type": "Document", "frameId": "F1"}},
        {"method": "Network.requestWillBeSent", "params": {"requestId": "r2", "type": "Document", "frameId": "IFR"}},
        {"method": "Network.responseReceived", "params": {"requestId": "r2", "response": {"status": 500}}},
        {"method": "Network.responseReceived", "params": {"requestId": "r1", "response": {"status": 404}}},
        {"method": "Network.loadingFinished", "params": {"requestId": "r1"}},
        {"method": "Network.loadingFailed", "params": {"requestId": "r2"}},
    ]}
    env.install(page_results([dict(PAGE, title="Bulunamadı")]), events)
    assert stealth.render("https://x.test/yok", scroll=False)["status"] == 404  # the iframe's 500 is not the page's


def test_missing_page_fields_fall_back(env):
    env.install(page_results([{}]))
    assert stealth.render("https://x.test/bos", scroll=False) == {"status": 200, "url": "https://x.test/bos",
                                                                 "title": "", "html": ""}


# --------------------------------------------------------------------------------------- challenge pages


def test_a_challenge_page_is_waited_out_and_the_real_page_read(env):
    challenge = {"html": "<div id='cf-browser-verification'></div>", "title": "Just a moment...",
                 "url": "https://x.test/a", "text": 40}
    events = {"Page.navigate": [
        {"method": "Network.requestWillBeSent", "params": {"requestId": "c1", "type": "Document", "frameId": "F1"}},
        {"method": "Network.responseReceived", "params": {"requestId": "c1", "response": {"status": 403}}},
        {"method": "Network.loadingFinished", "params": {"requestId": "c1"}}]}
    ws = env.install(page_results([challenge, PAGE]), events)
    out = stealth.render("https://x.test/a", scroll=False)
    assert out["title"] == "Haber" and out["status"] == 200  # cleared in place: the first 403 is not kept
    assert ws.methods().count("Page.createIsolatedWorld") == 2  # a fresh world after the page reloaded itself
    assert ws.methods().count("Page.getFrameTree") == 2


def test_a_403_with_little_content_keeps_its_status(env):
    events = {"Page.navigate": [
        {"method": "Network.requestWillBeSent", "params": {"requestId": "d", "type": "Document", "frameId": "F1"}},
        {"method": "Network.responseReceived", "params": {"requestId": "d", "response": {"status": 403}}},
        {"method": "Network.loadingFinished", "params": {"requestId": "d"}}]}
    env.install(page_results([{"html": "<p>Forbidden</p>", "title": "403", "url": "https://x.test/", "text": 9}]),
                events)
    assert stealth.render("https://x.test/", scroll=False)["status"] == 403


def test_a_challenge_that_never_clears_stops_after_four_tries(env):
    stuck = {"html": "<p>Checking your browser before accessing</p>", "title": "x", "url": "https://x.test/",
             "text": 30}
    ws = env.install(page_results([stuck]))
    out = stealth.render("https://x.test/", scroll=False, timeout=600)
    assert "Checking your browser" in out["html"]
    assert ws.methods().count("Page.createIsolatedWorld") == 5  # the first world and one after each of four waits


def test_a_challenge_stops_waiting_when_time_is_up(env):
    stuck = {"html": "", "title": "Attention Required! | Cloudflare", "url": "https://x.test/", "text": 0}
    ws = env.install(page_results([stuck]))
    stealth.render("https://x.test/", scroll=False, timeout=0.3)
    assert ws.methods().count("Page.createIsolatedWorld") == 1


@pytest.mark.parametrize("text", ["Just a moment", "px-captcha", "Pardon Our Interruption", "DDoS protection by"])
def test_challenge_markers(text):
    assert stealth.CHALLENGE.search(f"<title>{text}</title>")


# ------------------------------------------------------------------------------------------------- scroll


def test_the_page_is_scrolled_in_steps_until_the_bottom(env):
    ws = env.install(page_results([PAGE], scroll=[[900, 3000], [1700, 3000], [2998, 3000]]))
    stealth.render("https://x.test/feed")
    scrolls = [p for m, p in ws.sent if m == "Runtime.evaluate" and p["expression"] == stealth.SCROLL_JS]
    assert len(scrolls) == 3


def test_scrolling_stops_after_eight_steps_on_an_endless_page(env):
    ws = env.install(page_results([PAGE], scroll=[[900, 10**6]]))
    stealth.render("https://x.test/endless", timeout=600)
    scrolls = [p for m, p in ws.sent if m == "Runtime.evaluate" and p["expression"] == stealth.SCROLL_JS]
    assert len(scrolls) == 8


def test_scrolling_is_skipped_when_time_is_up(env):
    ws = env.install(page_results([PAGE], scroll=[[900, 10**6]]))
    stealth.render("https://x.test/slow", timeout=0.4)
    assert not [p for m, p in ws.sent if m == "Runtime.evaluate" and p["expression"] == stealth.SCROLL_JS]


def test_scroll_false_never_scrolls(env):
    ws = env.install(page_results([PAGE]))
    stealth.render("https://x.test/", scroll=False)
    assert all(p.get("expression") != stealth.SCROLL_JS for m, p in ws.sent if m == "Runtime.evaluate")


# ------------------------------------------------------------------------------------------------- errors


def test_a_devtools_error_becomes_a_render_error_and_the_tab_is_closed(env):
    ws = env.install({"Page.navigate": {"error": {"code": -32000, "message": "Cannot navigate to invalid URL"}},
                      **{k: v for k, v in page_results([PAGE]).items() if k != "Page.navigate"}})
    with pytest.raises(stealth.RenderError, match="Cannot navigate to invalid URL"):
        stealth.render("::bad", scroll=False)
    assert ws.closed and ("/json/close/T1", "GET") in env.http
    assert stealth._last_used == env.clock.t


def test_a_command_without_an_answer_times_out(env):
    env.install(page_results([PAGE]), silent={"Page.enable"})
    start = env.clock.t
    with pytest.raises(stealth.RenderError, match="Page.enable"):
        stealth.render("https://x.test/", scroll=False)
    assert env.clock.t - start >= 20  # the default command timeout, waited on the fake clock


def test_a_failing_page_script_is_a_render_error(env):
    results = page_results([PAGE])
    results["Runtime.evaluate"] = {"result": {}, "exceptionDetails": {"text": "Uncaught"}}
    env.install(results)
    with pytest.raises(stealth.RenderError, match="page script failed"):
        stealth.render("https://x.test/", scroll=False)


def test_closing_a_tab_whose_renderer_is_gone_is_quiet(env):
    env.close_error = OSError("connection refused")
    ws = env.install(page_results([PAGE]))
    assert stealth.render("https://x.test/a", scroll=False)["title"] == "Haber"
    assert ws.closed


def test_events_outside_a_command_are_collected_by_pump(env):
    ws = env.install()
    tab = stealth._Tab()
    ws.inbox.append(json.dumps({"method": "Network.requestWillBeSent", "params": {"requestId": "z"}}))
    ws.inbox.append(json.dumps({"method": "Page.frameNavigated", "params": {}}))
    tab.pump(1)
    assert tab.inflight == {"z"}
    tab.pump(0)  # nothing to wait for


# ------------------------------------------------------------------------------------------ network quiet


def test_settle_returns_once_the_network_is_quiet(env):
    env.install()
    tab = stealth._Tab()
    start = env.clock.t
    stealth._settle(tab, start + 30)
    assert env.clock.t - start < 2  # 0.8 s of quiet after the first look, not the whole timeout


def test_settle_gives_up_on_a_request_that_never_ends(env):
    env.install()
    tab = stealth._Tab()
    tab.inflight.add("longpoll")
    start = env.clock.t
    stealth._settle(tab, start + 30)
    assert 6 <= env.clock.t - start < 8  # a long-poll keeps one request open forever


def test_settle_stops_at_the_deadline(env):
    env.install()
    tab = stealth._Tab()
    tab.inflight.add("busy")
    start = env.clock.t
    stealth._settle(tab, start + 2)
    assert env.clock.t - start < 3


# ------------------------------------------------------------------------------------------------- launch


@pytest.fixture
def launch(monkeypatch, tmp_path):
    clock = Clock()
    monkeypatch.setattr(stealth, "time", NS(monotonic=clock.monotonic, time=clock.time, sleep=clock.sleep))
    monkeypatch.setattr(stealth, "_proc", None)
    monkeypatch.setattr(stealth, "_port", 0)
    monkeypatch.setattr(stealth, "_ua", "")
    monkeypatch.delenv("ALICE_RENDER_NO_SANDBOX", raising=False)
    import alice.app.builtin_browser as bbm

    monkeypatch.setattr(bbm, "find_chromium", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(bbm, "_free_port", lambda: 9666)
    popen: list = []

    def fake_popen(args, **kw):
        popen.append((args, kw))
        return Proc()

    monkeypatch.setattr(stealth.subprocess, "Popen", fake_popen)
    threads: list = []
    monkeypatch.setattr(stealth.threading, "Thread", lambda **kw: NS(start=lambda: threads.append(kw)))
    state = NS(clock=clock, popen=popen, threads=threads, answers=deque([{"User-Agent": EDGE_UA}]), bbm=bbm)

    def fake_http(path, method="GET"):
        assert path == "/json/version"
        item = state.answers.popleft() if len(state.answers) > 1 else state.answers[0]
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(stealth, "_http", fake_http)
    return state


def test_launch_hides_automation_and_strips_headless_from_the_user_agent(launch):
    stealth._launch()
    args, kw = launch.popen[0]
    assert args[0] == "/usr/bin/chromium" and args[-1] == "about:blank"
    assert "--remote-debugging-port=9666" in args and "--headless=new" in args
    assert "--disable-blink-features=AutomationControlled" in args
    assert "--enable-automation" not in args and "--no-sandbox" not in args
    profile = [a for a in args if a.startswith("--user-data-dir=")][0]
    assert profile.endswith("render-profile") and str(stealth.profile_dir()) in profile
    assert stealth.profile_dir().is_dir()  # created for the browser
    assert kw["stdin"] == subprocess.DEVNULL and kw["stdout"] == subprocess.DEVNULL
    assert stealth._port == 9666 and stealth._ua == EDGE_UA.replace("HeadlessChrome", "Chrome")
    assert launch.threads and launch.threads[0]["target"] is stealth._idle_watch and launch.threads[0]["daemon"]


def test_launch_without_sandbox_when_asked(launch, monkeypatch):
    monkeypatch.setenv("ALICE_RENDER_NO_SANDBOX", "1")
    stealth._launch()
    args = launch.popen[0][0]
    assert args[1:3] == ["--no-sandbox", "--disable-gpu"]


def test_launch_waits_for_the_devtools_port(launch):
    launch.answers = deque([OSError("refused"), OSError("refused"), {"User-Agent": "UA Chrome/1"}])
    stealth._launch()
    assert launch.clock.slept == [0.2, 0.2] and stealth._ua == "UA Chrome/1"


def test_launch_gives_up_and_stops_the_browser_when_the_port_never_answers(launch):
    launch.answers = deque([OSError("refused")])
    with pytest.raises(stealth.RenderError, match="did not open"):
        stealth._launch()
    assert stealth._proc is None and not launch.threads


def test_launch_without_a_chromium(launch, monkeypatch):
    monkeypatch.setattr(launch.bbm, "find_chromium", lambda: None)
    with pytest.raises(stealth.RenderError, match="no Chromium-based browser"):
        stealth._launch()
    assert launch.popen == []


# ----------------------------------------------------------------------------------------- local http


class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize("body,want", [(b'{"a": 1}', {"a": 1}), (b' [1, 2]', [1, 2]), (b"Target is closing", {}),
                                       (b"", {})])
def test_http_reads_json_only(monkeypatch, body, want):
    import urllib.request

    seen = []
    monkeypatch.setattr(stealth, "_port", 9777)
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: seen.append((req, timeout)) or _Resp(body))
    assert stealth._http("/json/new?about:blank", "PUT") == want
    req, timeout = seen[0]
    assert req.full_url == "http://127.0.0.1:9777/json/new?about:blank" and req.get_method() == "PUT" and timeout == 5


# --------------------------------------------------------------------------------------- shutdown, idle


def test_shutdown_terminates_and_kills_when_needed(monkeypatch):
    p = Proc()
    monkeypatch.setattr(stealth, "_proc", p)
    stealth.shutdown()
    assert p.calls == ["terminate", ("wait", 5)] and stealth._proc is None
    hung = Proc(hang=True)
    monkeypatch.setattr(stealth, "_proc", hung)
    stealth._shutdown()
    assert hung.calls == ["terminate", ("wait", 5), "kill"] and stealth._proc is None
    dead = Proc(alive=False)
    monkeypatch.setattr(stealth, "_proc", dead)
    stealth._shutdown()
    assert dead.calls == [] and stealth._proc is None
    stealth._shutdown()  # nothing running at all


def test_idle_watch_closes_the_renderer_after_the_idle_time(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(stealth, "time", NS(monotonic=clock.monotonic, time=clock.time, sleep=clock.sleep))
    p = Proc()
    monkeypatch.setattr(stealth, "_proc", p)
    monkeypatch.setattr(stealth, "_last_used", clock.t)
    stealth._idle_watch()
    assert stealth._proc is None and "terminate" in p.calls
    assert sum(clock.slept) > stealth.IDLE_SHUTDOWN  # it waited out the idle time in 30 s steps


def test_idle_watch_keeps_a_renderer_that_is_in_use(monkeypatch):
    clock = Clock()

    def sleep(s):
        clock.t += s
        stealth._last_used = clock.t  # a page is rendered every half minute
        if clock.t > 1000 + 3 * stealth.IDLE_SHUTDOWN:
            stealth._proc.alive = False  # ends the loop

    monkeypatch.setattr(stealth, "time", NS(monotonic=clock.monotonic, time=clock.time, sleep=sleep))
    p = Proc()
    monkeypatch.setattr(stealth, "_proc", p)
    monkeypatch.setattr(stealth, "_last_used", clock.t)
    stealth._idle_watch()
    assert p.calls == []


def test_idle_watch_ends_when_the_renderer_is_gone(monkeypatch):
    monkeypatch.setattr(stealth, "_proc", None)
    monkeypatch.setattr(stealth, "time", NS(sleep=lambda s: pytest.fail("should not wait")))
    stealth._idle_watch()


# -------------------------------------------------------------------------------------------- available


def test_available_follows_find_chromium(monkeypatch):
    import alice.app.builtin_browser as bbm

    monkeypatch.setattr(stealth, "available", REAL_AVAILABLE)
    monkeypatch.setattr(bbm, "find_chromium", lambda: "/usr/bin/chromium")
    assert stealth.available() is True
    monkeypatch.setattr(bbm, "find_chromium", lambda: None)
    assert stealth.available() is False

    def broken():
        raise RuntimeError("registry")

    monkeypatch.setattr(bbm, "find_chromium", broken)
    assert stealth.available() is False


def test_running_follows_the_process(monkeypatch):
    monkeypatch.setattr(stealth, "_proc", None)
    assert not stealth._running()
    monkeypatch.setattr(stealth, "_proc", Proc())
    assert stealth._running()
    monkeypatch.setattr(stealth, "_proc", Proc(alive=False))
    assert not stealth._running()
