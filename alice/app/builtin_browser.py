"""Built-in browser: ALICE's own Chromium, shown live in a panel inside the app.

Like the agent browser in ChatGPT/Claude: the browser runs invisibly (headless) and has a persistent profile
(~/.alice/builtin-browser; sites you have logged in to once stay logged in). Both sides connect to the same browser:

* The agent drives the page through the browser tool (Playwright, connect_over_cdp).
* The app connects over the DevTools protocol, without Playwright, and shows the screen live; the user can take over
  control at any moment by clicking on the image and typing. The image keeps streaming while the agent works too (it is not
  tied to Playwright's single thread).

The page's console errors and failed network requests are also collected, so ALICE can verify a UI change by
"run it, open it, look at the errors" (the preview tool).

The browser has no debugging port, which any program could use: both sides go through alice/app/cdp_pipe.py.
"""

from __future__ import annotations

import base64
import itertools
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any

from alice import give_back
from alice.app import cdp_pipe
from alice.config import alice_home
from alice.i18n import _

logger = logging.getLogger(__name__)

VIEWPORT = (1280, 800)
LOG_MAX = 300
KEYS = {"Enter": 13, "Backspace": 8, "Tab": 9, "Escape": 27, "Delete": 46, "ArrowLeft": 37, "ArrowUp": 38,
        "ArrowRight": 39, "ArrowDown": 40, "Home": 36, "End": 35, "PageUp": 33, "PageDown": 34}


class BrowserError(RuntimeError):
    pass


def find_chromium() -> str | None:
    """The Chromium to use: ALICE_CHROMIUM, Edge/Chrome, and last the default browser (if it is Chromium-based).
    For invisible runs Edge and Chrome are the most reliable (derivatives like Opera GX can open windows/prompts at
    startup)."""
    from alice.tools.browser import default_browser_exe, is_chromium

    cands = [os.environ.get("ALICE_CHROMIUM", "")]
    if sys.platform == "win32":
        pf = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        cands += [str(Path(b) / rel) for rel in (r"Microsoft\Edge\Application\msedge.exe",
                                                 r"Google\Chrome\Application\chrome.exe") for b in pf if b]
    else:
        import shutil

        cands += [shutil.which(n) or "" for n in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge")]
    cands.append(default_browser_exe() or "")
    for c in cands:
        if c and Path(c).is_file() and is_chromium(c):
            return c
    return None


class CDPPage:
    """DevTools connection to one tab: sends commands, collects console and network events."""

    def __init__(self, ws_url: str, enable: bool = True):
        self.ws = cdp_pipe.connect(ws_url)
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._waiting: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self.logs: deque[dict[str, Any]] = deque(maxlen=LOG_MAX)
        self._urls: dict[str, str] = {}
        self.closed = False
        threading.Thread(target=self._read, daemon=True, name="alice-cdp").start()
        for m in ("Page.enable", "Runtime.enable", "Log.enable", "Network.enable") if enable else ():
            try:
                self.send(m, timeout=5)
            except BrowserError:
                pass  # an older browser may lack the domain; the page still works

    def _read(self) -> None:
        try:
            for raw in self.ws:
                msg = json.loads(raw)
                if "id" in msg:
                    slot = self._waiting.pop(msg["id"], None)
                    if slot is not None:
                        slot[1].update(msg)
                        slot[0].set()
                else:
                    self._event(msg.get("method", ""), msg.get("params") or {})
        except Exception:  # noqa: BLE001 - connection closed
            pass
        self.closed = True
        for ev, box in list(self._waiting.values()):
            box["error"] = {"message": _("the tab connection closed")}
            ev.set()

    def _event(self, method: str, p: dict[str, Any]) -> None:
        now = time.time()
        if method == "Runtime.consoleAPICalled" and p.get("type") in ("error", "warning", "assert"):
            text = " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args") or [])
            self.logs.append({"t": now, "kind": "console", "level": p.get("type"), "text": text[:1000]})
        elif method == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            text = (d.get("exception") or {}).get("description") or d.get("text") or "error"
            self.logs.append({"t": now, "kind": "exception", "level": "error", "text": str(text)[:1500],
                              "url": d.get("url", ""), "line": d.get("lineNumber")})
        elif method == "Log.entryAdded":
            e = p.get("entry") or {}
            if e.get("level") in ("error", "warning"):
                self.logs.append({"t": now, "kind": "log", "level": e.get("level"), "text": str(e.get("text"))[:1000],
                                  "url": e.get("url", "")})
        elif method == "Network.requestWillBeSent":
            self._urls[p.get("requestId", "")] = (p.get("request") or {}).get("url", "")
            if len(self._urls) > 2000:
                self._urls.clear()
        elif method == "Network.responseReceived":
            r = p.get("response") or {}
            if int(r.get("status") or 0) >= 400:
                self.logs.append({"t": now, "kind": "network", "level": "error",
                                  "text": f"HTTP {r.get('status')} {r.get('url', '')}"[:600]})
        elif method == "Network.loadingFailed" and not p.get("canceled"):
            url = self._urls.get(p.get("requestId", ""), "")
            self.logs.append({"t": now, "kind": "network", "level": "error",
                              "text": f"{p.get('errorText', 'failed to load')} {url}"[:600]})
        elif method == "Page.frameNavigated" and not (p.get("frame") or {}).get("parentId"):
            self.logs.append({"t": now, "kind": "nav", "level": "info", "text": (p.get("frame") or {}).get("url", "")})

    def send(self, method: str, params: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
        if self.closed:
            raise BrowserError(_("the tab connection closed"))
        mid = next(self._ids)
        ev, box = threading.Event(), {}
        self._waiting[mid] = (ev, box)
        with self._lock:
            self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        if not ev.wait(timeout):
            self._waiting.pop(mid, None)
            raise BrowserError(_("{method} did not answer", method=method))
        if "error" in box:
            raise BrowserError(str(box["error"].get("message") or box["error"]))
        return box.get("result") or {}

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------------------- leftover browser processes
def _headless_browsers(profile: Path) -> list[tuple[int, int]]:
    """(debug port or 0, pid) of headless Chromium processes started with this profile and still running: one keeps the
    profile's lock, and a new one can't start with the same --user-data-dir. Only a version of ALICE from before the
    pipe gave its browser a port, and that one can outlive it.
    Processes are matched by their arguments, not their name: the profile folder is ALICE's own, and the browser's name
    differs per platform and build (msedge.exe, chrome, "Google Chrome", chromium-browser, or ALICE_CHROMIUM's)."""
    try:
        import psutil
    except ImportError:
        return []
    want = str(profile.resolve()).lower()
    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            args = [str(a) for a in (p.info.get("cmdline") or [])]
            if "--headless" not in " ".join(args):
                continue
            if not any(a.lower().endswith("--user-data-dir=" + want) for a in args):
                continue
            if any(a.startswith("--type=") for a in args):
                continue  # a renderer or another child: it ends with its browser
            port = 0
            for a in args:
                if a.startswith("--remote-debugging-port="):
                    port = int(a.split("=", 1)[1].strip('"') or 0)
            if port or "--remote-debugging-pipe" in args:
                out.append((port, p.info["pid"]))
        except Exception:  # noqa: BLE001 - a process may vanish while we look at it
            continue
    return out


def _in_use(pid: int) -> bool:
    """Was this browser started by another ALICE process that is still running (the app on its own beside the core)?"""
    try:
        import psutil

        parent = psutil.Process(pid).parent()  # None too when its number went to a newer process
        if parent is None or parent.pid == os.getpid():
            return False
        return any(Path(a).stem.lower().startswith("alice") for a in parent.cmdline())
    except Exception:  # noqa: BLE001 - gone, or not ours to read
        return False


def _ask_to_close(port: int, pid: int) -> None:
    """Let a browser with a debugging port end properly: ended by force, it loses the sign-ins of the last seconds."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as r:  # noqa: S310 - local
            url = json.loads(r.read())["webSocketDebuggerUrl"]
        ws = cdp_pipe.connect(url)
        try:
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
            import psutil

            psutil.Process(pid).wait(5)
        finally:
            ws.close()
    except Exception:  # noqa: BLE001 - it doesn't answer: ended by force
        pass


def end_leftovers(profile: Path) -> None:
    """End what an earlier run left behind on this profile, so that a new browser can start with it."""
    for port, pid in _headless_browsers(profile):
        if _in_use(pid):
            raise BrowserError(_("another ALICE window is using the built-in browser; close it there first"))
        if port:
            _ask_to_close(port, pid)
        _kill_tree(pid)


def _kill_tree(pid: int) -> None:
    """End a browser we did not start ourselves, with its renderer/utility children (they keep the profile locked)."""
    try:
        import psutil
        proc = psutil.Process(pid)
        for child in proc.children(recursive=True):
            try:
                child.kill()
            except Exception:  # noqa: BLE001
                pass
        proc.kill()
        proc.wait(5)
    except Exception:  # noqa: BLE001
        pass


class BuiltinBrowser:
    def __init__(self, profile: Path | None = None):
        self.profile = profile or alice_home() / "builtin-browser"
        self.proc: subprocess.Popen | None = None
        self.pipe: cdp_pipe.Browser | None = None
        self._pages: dict[str, CDPPage] = {}
        self.target = ""  # tab the user picked in the panel; empty: the most recently active one
        self._lock = threading.Lock()
        # Tab connections: the panel's frame requests, the input endpoint and the agent's tool modify them at once.
        # Separate from start()'s lock so it doesn't deadlock when page() calls start().
        self._pages_lock = threading.Lock()
        self._vp: tuple[int, int] | None = None  # viewport size currently emulated for the panel frames
        # Seconds without use (agent tool, panel frames, input) before the browser is closed; 0 = keep it open. It
        # opens again on the next use with the same profile, so logins stay; ~300 MB in ~9 processes sat idle (#1175).
        self.idle_close = 0.0
        self.last_used = time.monotonic()
        self._idle_stop = threading.Event()
        self._idle_thread: threading.Thread | None = None
        give_back.track(self)

    # --------------------------------------------------------------------------------------------- lifecycle
    @property
    def endpoint(self) -> str:
        self.start()
        pipe = self.pipe
        if pipe is None:  # closed again at this very moment
            raise BrowserError(_("the built-in browser is off"))
        return pipe.endpoint

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    no_sandbox = False  # if the renderer can't start in the sandbox (restricted environment), retry once without it

    def touch(self) -> None:
        """Something used the browser: the idle countdown starts again."""
        self.last_used = time.monotonic()

    def close_if_idle(self, now: float | None = None) -> bool:
        """Close the browser after idle_close seconds without use; True if it was closed."""
        if self.idle_close <= 0:
            return False
        with self._lock:
            now = time.monotonic() if now is None else now
            if not self.running() or now < self.last_used + self.idle_close:
                return False
            self.stop()
            logger.info("built-in browser closed after %.0f s without use", time.monotonic() - self.last_used)
            return True

    gives = "browser"

    def give_back(self) -> str:
        if not self.running():
            return ""
        if self.idle_close <= 0:
            return give_back.KEPT
        used = self.last_used
        if give_back.in_use(used):
            return give_back.BUSY
        # as if the idle time had passed since that use; one that comes in between keeps it open
        return give_back.FREED if self.close_if_idle(used + self.idle_close) else give_back.BUSY

    def _idle_loop(self) -> None:
        while not self._idle_stop.wait(min(30.0, max(1.0, self.idle_close / 4))):
            try:
                self.close_if_idle()
            except Exception:  # noqa: BLE001 - the check must keep running
                logger.debug("built-in browser idle check failed", exc_info=True)

    def start(self) -> None:
        self.touch()
        if self.idle_close > 0 and (self._idle_thread is None or not self._idle_thread.is_alive()):
            self._idle_thread = threading.Thread(target=self._idle_loop, daemon=True, name="alice-browser-idle")
            self._idle_thread.start()
        with self._lock:
            if self.running():
                return
            exe = find_chromium()
            if not exe:
                raise BrowserError(_("No Chromium-based browser found (Edge, Chrome). Give the path with ALICE_CHROMIUM."))
            self.profile.mkdir(parents=True, exist_ok=True)
            end_leftovers(self.profile)
            self._launch(exe)
            if not self._renders() and not self.no_sandbox:
                # The browser started but the page-rendering process isn't responding (in some restricted
                # environments the renderer sandbox can't start): restart once without the sandbox.
                self._kill()
                self.no_sandbox = True
                self._launch(exe)
            if not self._renders():
                self._kill()
                raise BrowserError(_("the built-in browser opened but can't draw the page"))

    def _launch(self, exe: str) -> None:
        args = [exe, f"--user-data-dir={self.profile}", "--headless=new",
                f"--window-size={VIEWPORT[0]},{VIEWPORT[1]}", "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate,MediaRouter",
                *(["--no-sandbox", "--disable-gpu"] if self.no_sandbox else []),
                *os.environ.get("ALICE_BROWSER_FLAGS", "").split(), "about:blank"]
        try:
            self.pipe = cdp_pipe.Browser(args)
        except ConnectionError as e:
            raise BrowserError(_("the built-in browser did not open")) from e
        self.proc = self.pipe.proc

    def _renders(self) -> bool:
        """Is the page really working: can a small expression be evaluated on a blank page within 5 s."""
        try:
            tabs = [t for t in self._http("/json/list") if t.get("type") == "page"]
            if not tabs:
                return False
            conn = CDPPage(tabs[0]["webSocketDebuggerUrl"], enable=False)
            try:
                r = conn.send("Runtime.evaluate", {"expression": "1+1", "returnByValue": True}, timeout=5)
                return (r.get("result") or {}).get("value") == 2
            finally:
                conn.close()
        except (BrowserError, OSError, KeyError):
            return False
        except Exception:  # noqa: BLE001 - could not connect
            return False

    def _kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass  # already killed; the OS reaps it
        self._let_go()

    def _let_go(self) -> None:
        self.proc, pipe, self.pipe = None, self.pipe, None
        if pipe is not None:
            pipe.close()

    def stop(self) -> None:
        with self._pages_lock:
            pages = list(self._pages.values())
            self._pages.clear()
        for p in pages:
            p.close()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self._let_go()
        self._vp = None  # a new process starts with the plain window size

    # ---------------------------------------------------------------------------------------------------- tabs
    def _http(self, path: str) -> Any:
        pipe = self.pipe
        if pipe is None:
            raise ConnectionError(_("the built-in browser is off"))
        return pipe.http(path)

    def tabs(self) -> list[dict[str, Any]]:
        if not self.running():
            return []
        rows = [t for t in self._http("/json/list") if t.get("type") == "page"]
        return [{"id": t["id"], "title": t.get("title") or t.get("url", ""), "url": t.get("url", ""),
                 "ws": t.get("webSocketDebuggerUrl", "")} for t in rows]

    def current(self) -> dict[str, Any]:
        tabs = self.tabs()
        if not tabs:
            self._http("/json/new?about:blank")
            tabs = self.tabs()
        for t in tabs:
            if t["id"] == self.target:
                return t
        return tabs[0]  # the most recently active one (the one the agent is working on)

    def page(self) -> tuple[CDPPage, dict[str, Any]]:
        self.start()
        tab = self.current()
        live = {t["id"] for t in self.tabs()}
        with self._pages_lock:
            conn = self._pages.get(tab["id"])
            if conn is None or conn.closed:
                conn = self._pages[tab["id"]] = CDPPage(tab["ws"])
            gone = [self._pages.pop(k) for k in list(self._pages) if k not in live and k != tab["id"]]
        for old in gone:
            old.close()
        return conn, tab

    def select(self, tab_id: str) -> None:
        self.target = tab_id
        try:
            self._http(f"/json/activate/{tab_id}")
        except OSError:
            pass  # the tab stays where it is; later commands still target it

    def new_tab(self, url: str = "about:blank") -> None:
        from urllib.parse import quote

        t = self._http(f"/json/new?{quote(_normalize(url), safe=':/?&=#%')}")
        self.target = t.get("id", "")

    def close_tab(self, tab_id: str) -> None:
        self._http(f"/json/close/{tab_id}")
        if self.target == tab_id:
            self.target = ""

    # ------------------------------------------------------------------------------------------- frame/input
    def frame(self, quality: int = 60, width: int = 0, height: int = 0) -> dict[str, Any]:
        """Screenshot for the panel. When the panel's pixel size is given, the browser viewport is emulated at exactly
        that size: the shot used to be the 1280x800 window while the panel is ~760 wide, so the picture stopped
        halfway down the panel and the rest stayed as empty white space. The override is per tab in CDP and is set
        only when the size or the tab changes, so the page is not relaid out on every frame."""
        conn, tab = self.page()
        if width and height:
            size = (max(320, min(3840, int(width))), max(240, min(2160, int(height))))
            if (tab["id"], size) != self._vp:
                try:
                    conn.send("Emulation.setDeviceMetricsOverride",
                              {"width": size[0], "height": size[1], "deviceScaleFactor": 1, "mobile": False},
                              timeout=5)
                    self._vp = (tab["id"], size)
                except BrowserError:
                    pass  # an older Chromium without the command: fall back to the window size
        shot = conn.send("Page.captureScreenshot", {"format": "jpeg", "quality": quality}, timeout=10)
        m = conn.send("Page.getLayoutMetrics")
        vp = m.get("cssVisualViewport") or m.get("cssLayoutViewport") or {}
        return {"ok": True, "b64": shot.get("data", ""), "url": tab["url"], "title": tab["title"], "tab": tab["id"],
                "w": int(vp.get("clientWidth") or VIEWPORT[0]), "h": int(vp.get("clientHeight") or VIEWPORT[1])}

    def screenshot_png(self) -> str:
        """Full-page-free PNG for the agent's own vision. The panel's viewport emulation is dropped first so the agent
        sees the real window, not the panel's crop."""
        conn, _page = self.page()
        if self._vp is not None:
            try:
                conn.send("Emulation.clearDeviceMetricsOverride", timeout=5)
            except BrowserError:
                # Older Chromium or a dropped connection: nothing to undo, but forget the state so the next frame
                # re-applies the panel size instead of assuming it is still in effect.
                logger.debug("could not clear the viewport emulation", exc_info=True)
            self._vp = None
        return conn.send("Page.captureScreenshot", {"format": "png"}, timeout=15).get("data", "")

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        conn, _page = self.page()
        base = {"x": x, "y": y, "button": button, "clickCount": count}
        conn.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        conn.send("Input.dispatchMouseEvent", {"type": "mousePressed", **base})
        conn.send("Input.dispatchMouseEvent", {"type": "mouseReleased", **base})

    def scroll(self, x: float, y: float, dy: float) -> None:
        conn, _page = self.page()
        conn.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": dy})

    def type_text(self, text: str) -> None:
        conn, _page = self.page()
        conn.send("Input.insertText", {"text": text})

    def key(self, name: str, modifiers: int = 0) -> None:
        conn, _page = self.page()
        code = KEYS.get(name)
        if code is None:
            raise BrowserError(_("unknown key: {name}", name=name))
        down = {"type": "rawKeyDown", "key": name, "code": name, "windowsVirtualKeyCode": code, "modifiers": modifiers}
        if name == "Enter":
            down = {**down, "type": "keyDown", "text": "\r"}
        conn.send("Input.dispatchKeyEvent", down)
        conn.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": name, "code": name,
                                             "windowsVirtualKeyCode": code, "modifiers": modifiers})

    def navigate(self, url: str) -> str:
        conn, _page = self.page()
        url = _normalize(url)
        conn.send("Page.navigate", {"url": url}, timeout=30)
        return url

    def history(self, step: str) -> None:
        conn, _page = self.page()
        if step == "reload":
            conn.send("Page.reload")
        else:
            conn.send("Runtime.evaluate", {"expression": "history.back()" if step == "back" else "history.forward()"})

    def wait_load(self, timeout: float = 15.0) -> bool:
        conn, _page = self.page()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                state = conn.send("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True})
                if (state.get("result") or {}).get("value") == "complete":
                    return True
            except BrowserError:
                pass  # page busy navigating: ask again
            time.sleep(0.3)
        return False

    def logs(self, since: float = 0.0, errors_only: bool = True) -> list[dict[str, Any]]:
        conn, _page = self.page()
        return [r for r in list(conn.logs) if r["t"] >= since and (not errors_only or r["level"] in ("error", "warning"))]


# Schemes the panel never opens: they run script in the page or read local files (view-source:file:///... shows a
# file too), and anything ALICE or the user types into the address bar ends up here.
BLOCKED_SCHEMES = frozenset({"file", "javascript", "data", "vbscript", "view-source"})
_C0 = "".join(chr(c) for c in range(33))  # what the URL standard strips from the front: controls and space


def _scheme(url: str) -> str:
    """The scheme as the browser reads it: leading control characters are skipped, tabs and newlines inside are
    dropped (a tab in the middle of "javascript:" still counts) and case is ignored. Empty when there is no scheme."""
    head = "".join(ch for ch in url.lstrip(_C0).split("/", 1)[0] if ch not in "\t\n\r")
    name, sep, _rest = head.partition(":")
    if not sep or not name or not name[0].isalpha():
        return ""
    if not all(ch.isalnum() or ch in "+-." for ch in name):
        return ""
    return name.lower()


def _normalize(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return "about:blank"
    scheme = _scheme(url)
    if scheme in BLOCKED_SCHEMES:
        raise BrowserError(f"the built-in browser does not open {scheme}: addresses")
    if "://" in url or url.startswith("about:"):
        return url
    if url.startswith(("localhost", "127.0.0.1")) or (":" in url.split("/")[0] and "." not in url.split(":")[0]):
        return "http://" + url
    if " " in url or "." not in url:
        from urllib.parse import quote_plus

        return "https://www.google.com/search?q=" + quote_plus(url)
    return "https://" + url


def b64_size(b64: str) -> int:
    return len(base64.b64decode(b64)) if b64 else 0
