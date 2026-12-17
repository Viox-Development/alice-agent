"""alice/tools/browser.py: the endpoint probes, Windows defaults, driver cleanup and the second try after a dropped
connection. Playwright is faked; the probes talk to a small local HTTP server."""

from __future__ import annotations

import http.server
import subprocess
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import procgroup
from alice.tools import browser
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config
from tests.test_browser_tool import FakeChromium, FakePage, TargetClosedError, make_session


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}, tool_output_chars=4000))


@pytest.fixture
def fake_pw(monkeypatch):
    chromium = FakeChromium()
    stopped: list[bool] = []
    pw = SimpleNamespace(chromium=chromium, stop=lambda: stopped.append(True))
    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = lambda: SimpleNamespace(start=lambda: pw)
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", mod)
    monkeypatch.setattr(browser, "default_browser_exe", lambda: None)
    return chromium, stopped


@pytest.fixture
def server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = {"/json/version": b"{}", "/alice-bridge": b"alice-bridge 1"}.get(self.path, b"nope")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


# ------------------------------------------------------------------------------ probes
def test_live_endpoints_answer(server):
    assert browser.cdp_alive(f"http://127.0.0.1:{server}/") is True
    assert browser._port_open(server) is True
    assert browser.bridge_alive(server) is True


def test_devtools_port_file_from_the_browser_folders(server, tmp_path, monkeypatch):
    env, sub = browser.USER_DATA_DIRS[0]
    folder = tmp_path / sub
    folder.mkdir(parents=True)               # Windows sub-folders are nested (Opera Software\Opera GX Stable)
    for other_env, _sub in browser.USER_DATA_DIRS:
        monkeypatch.delenv(other_env, raising=False)
    monkeypatch.setenv(env, str(tmp_path))
    assert browser.devtools_active_endpoint() is None                      # no file yet
    (folder / "DevToolsActivePort").write_text(f"{server}\n/devtools/browser/abc\n", encoding="utf-8")
    assert browser.devtools_active_endpoint() == f"ws://127.0.0.1:{server}/devtools/browser/abc"
    (folder / "DevToolsActivePort").write_text(f"{server}\n", encoding="utf-8")
    assert browser.devtools_active_endpoint() == f"http://127.0.0.1:{server}"
    (folder / "DevToolsActivePort").write_text("not a port", encoding="utf-8")
    assert browser.devtools_active_endpoint() is None


# ------------------------------------------------------------------------------ Windows defaults
def test_default_browser_exe(monkeypatch):
    assert sys.platform == "win32" or browser.default_browser_exe() is None
    values = {"ProgId": "OperaGXStable", "": r'"C:\Users\u\AppData\Local\Programs\Opera GX\opera.exe" -- "%1"'}

    @__import__("contextlib").contextmanager
    def open_key(root, path):
        yield path

    fake = types.SimpleNamespace(HKEY_CURRENT_USER=1, HKEY_CLASSES_ROOT=2, OpenKey=open_key,
                                 QueryValueEx=lambda k, name: (values[name], 1))
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(browser.sys, "platform", "win32")
    assert browser.default_browser_exe() == r"C:\Users\u\AppData\Local\Programs\Opera GX\opera.exe"

    def missing(k, name):
        raise OSError("no such value")

    fake.QueryValueEx = missing
    assert browser.default_browser_exe() is None


def test_ensure_bridge_on_windows_starts_as_alices_child_without_a_console(monkeypatch, tmp_path):
    import time

    (tmp_path / "python.exe").write_text("")
    (tmp_path / "pythonw.exe").write_text("")
    started = []
    alive = iter([False, False, True])
    monkeypatch.setattr(browser, "bridge_alive", lambda port, timeout=0.4: next(alive))
    monkeypatch.setattr(browser.sys, "platform", "win32")
    monkeypatch.setattr(browser.sys, "executable", str(tmp_path / "python.exe"))
    for name, value in (("DETACHED_PROCESS", 8), ("CREATE_NEW_PROCESS_GROUP", 512), ("CREATE_NO_WINDOW", 1 << 27)):
        monkeypatch.setattr(subprocess, name, value, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    assert browser.ensure_bridge(9339) is True
    cmd, kw = started[0]
    assert Path(cmd[0]).name == "pythonw.exe" and cmd[1:] == ["-m", "alice.tools.browser_bridge", "--port", "9339"]
    # Not detached any more: a child of ALICE in its job, ending with ALICE (#1198); suspended only until it joins.
    assert kw["creationflags"] & ~procgroup.CREATE_SUSPENDED == 512 | (1 << 27) and kw["start_new_session"] is False


# ------------------------------------------------------------------------------ session setup
def test_start_failure_survives_a_driver_that_will_not_stop(fake_pw, monkeypatch):
    chromium, _stopped = fake_pw
    chromium.fail_all = True
    monkeypatch.setattr(browser, "user_browser_endpoint", lambda cdp, port: None)
    pw = sys.modules["playwright.sync_api"].sync_playwright().start()
    pw.stop = lambda: (_ for _ in ()).throw(RuntimeError("driver already gone"))
    with pytest.raises(RuntimeError, match="kanal yok"):
        browser.BrowserSession(executable="/opt/opera")


def test_launch_falls_back_to_bundled_chromium(fake_pw, monkeypatch):
    chromium, _ = fake_pw
    chromium.fail_channels = ("chrome", "msedge")
    monkeypatch.setattr(browser, "user_browser_endpoint", lambda cdp, port: None)
    browser.BrowserSession(headless=True)
    assert [c[1] for c in chromium.calls] == ["chrome", "msedge", None]


# ------------------------------------------------------------------------------ session state
def test_aborted_session_is_dead_and_abort_without_a_driver():
    s = make_session()
    s.driver_pid = None
    s.abort("stop")
    assert s.aborted == "stop" and s.alive() is False
    s.abort("timeout")                                                     # the first reason stays
    assert s.aborted == "stop"


def test_abort_kills_the_driver_process():
    pytest.importorskip("psutil")                                         # abort() kills the driver with psutil
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        s = make_session()
        s.driver_pid = proc.pid
        s.abort("timeout")
        assert proc.wait(5) is not None
        gone = make_session()
        gone.driver_pid = proc.pid                                         # already exited: no error
        gone.abort("timeout")
        # Ask the process handle, not psutil: on Windows the exited process stays in the process table as "running"
        # while our Popen handle is open, and its pid can be reused by another process.
        assert proc.poll() is not None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(5)


def test_targets_title_and_visible_page_survive_errors(monkeypatch):
    from alice.tools import desktop

    s = make_session(attached=True)
    s._browser.new_browser_cdp_session = lambda: (_ for _ in ()).throw(RuntimeError("cdp refused"))
    assert s.targets() == [] and s.title_of(s.page) == ""
    own = make_session()
    own.page.title = lambda: (_ for _ in ()).throw(RuntimeError("page closed"))
    assert own.title_of(own.page) == ""
    att = make_session([FakePage("https://github.com/")], attached=True)
    monkeypatch.setattr(desktop, "active_title", lambda: (_ for _ in ()).throw(OSError("no desktop")))
    assert att._visible_page() is None
    monkeypatch.setattr(desktop, "active_title", lambda: "Gelen Kutusu - Opera")
    assert att._visible_page() is None                                     # the title is of a tab not in this context


def test_evaluate_on_a_tab_that_will_not_come_to_front():
    s = make_session(attached=True)
    s.page.bring_to_front = lambda: (_ for _ in ()).throw(RuntimeError("tab gone"))
    s.page.eval_result = lambda *a, **k: 42
    assert s.evaluate("1 + 1") == 42


# ------------------------------------------------------------------------------ driver cleanup
def test_kill_drivers_survives_psutil_errors(monkeypatch):
    psutil = pytest.importorskip("psutil")

    class Proc:
        def __init__(self, pid, cmd, ppid=1, kill_error=False):
            self.pid, self._cmd, self._ppid, self._kill_error = pid, cmd, ppid, kill_error

        def cmdline(self):
            if self._cmd is None:
                raise psutil.NoSuchProcess(self.pid)
            return self._cmd

        def ppid(self):
            return self._ppid

        def kill(self):
            if self._kill_error:
                raise psutil.AccessDenied(self.pid)

    kids = [Proc(1, None), Proc(2, ["node", "playwright", "run-driver"], kill_error=True),
            Proc(3, ["node", "playwright", "run-driver"])]
    monkeypatch.setattr(psutil, "Process", lambda *a: SimpleNamespace(children=lambda recursive: kids))
    assert browser.kill_playwright_drivers() == 1

    def broken(*a):
        raise psutil.Error("no access")

    monkeypatch.setattr(psutil, "Process", broken)
    assert browser.kill_playwright_drivers() == 0


def test_drop_browser_survives_a_failing_close(ctx):
    s = make_session()
    s.close = lambda: (_ for _ in ()).throw(RuntimeError("already closed"))
    ctx.state["browser"] = s
    browser.drop_browser(ctx)
    assert "browser" not in ctx.state


# ------------------------------------------------------------------------------ the second try
def _dead_then(ctx, monkeypatch, second):
    old = make_session(attached=True)
    old.snapshot = lambda *a, **k: (_ for _ in ()).throw(TargetClosedError("Target page, context or browser has been closed"))
    ctx.state["browser"] = old
    fresh = make_session()
    fresh.snapshot = second(fresh)
    monkeypatch.setattr(browser, "BrowserSession", lambda **kw: fresh)
    return fresh


@pytest.mark.parametrize("second, error, match", [
    (lambda s: lambda *a, **k: (_ for _ in ()).throw(ToolError("element not found")), ToolError, "element not found"),
    (lambda s: lambda *a, **k: (_ for _ in ()).throw(ValueError("bad page")), ValueError, "bad page"),
])
def test_second_try_passes_other_errors_through(ctx, monkeypatch, second, error, match):
    _dead_then(ctx, monkeypatch, second)
    with pytest.raises(error, match=match):
        browser.Browser().run(ctx, "snapshot")


@pytest.mark.parametrize("reason, match", [("stop", "stopped"), ("timeout", "failed with a new connection too")])
def test_second_try_cut_by_stop_or_timeout(ctx, monkeypatch, reason, match):
    def second(s):
        def hang(*a, **k):
            s.aborted = reason
            raise TargetClosedError("Connection closed while reading from the driver")

        return hang

    _dead_then(ctx, monkeypatch, second)
    with pytest.raises(ToolError, match=match):
        browser.Browser().run(ctx, "snapshot")
    assert "browser" not in ctx.state


# ------------------------------------------------------------------------------ actions
def test_snapshot_after_a_page_that_never_loads(ctx):
    s = make_session()
    ctx.state["browser"] = s
    s.page.wait_for_load_state = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("still loading"))
    s.snapshot = lambda limit=120: []
    assert browser.Browser().run(ctx, "press", keys="Escape").text.startswith("key: Escape")


def test_download_needs_a_url_and_downloads_explain_their_state(ctx, monkeypatch):
    from alice.tools import fetch_file

    ctx.state["browser"] = make_session()
    with pytest.raises(ToolError, match="download needs url"):
        browser.Browser().run(ctx, "download")
    monkeypatch.setattr(fetch_file, "jobs", lambda: [
        {"url": "https://x.com/a.zip", "state": "in_progress"},
        {"url": "https://x.com/b.zip", "file": "/d/b.zip", "state": "interrupted", "error": "disk full"},
        {"url": "https://x.com/c.zip", "file": "/d/c.zip", "state": "in_progress", "bytes": 50, "total": 200}])
    rows = browser.Browser().run(ctx, "downloads").text.splitlines()
    assert rows[0].endswith("a save dialog may be waiting (the download action doesn't open this dialog)")
    assert rows[1].endswith("| error: disk full") and rows[2].endswith("| %25")
