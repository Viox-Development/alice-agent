"""Open the application window.

Order: pywebview (native app window via Edge WebView2 on Windows) ->
Edge/Chrome --app mode (standalone window without an address bar) -> default browser.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path, PurePath
from typing import Any, Callable

from alice.app import once
from alice.config import alice_home
from alice.i18n import _

log = logging.getLogger("alice.app.window")


def _browser_candidates() -> list[str]:
    out: list[str] = []
    if sys.platform == "win32":
        pf = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files"),
              os.environ.get("LOCALAPPDATA", "")]
        for base in pf:
            out += [str(Path(base) / r"Microsoft\Edge\Application\msedge.exe"),
                    str(Path(base) / r"Google\Chrome\Application\chrome.exe")]
    elif sys.platform == "darwin":
        out += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            out.append(w)
    return [p for p in out if p and Path(p).exists()]


def _watch(watch: Callable[[], str | None], close: Callable[[], None], load: Callable[[str], None]) -> None:
    """watch() every second: "" = continue, new address = go to it, None = close (see alice/app/host.py follow)."""
    def loop() -> None:
        while True:
            time.sleep(1.0)
            try:
                r = watch()
            except Exception:  # noqa: BLE001 - watcher error should not close the window
                continue
            try:
                if r is None:
                    close()
                    return
                if r:
                    load(r)
            except Exception:  # noqa: BLE001 - window might already be closed
                return

    threading.Thread(target=loop, daemon=True, name="alice-window-watch").start()


WINDOW_SIZE = (1320, 880)  # first launch, or when the saved size can't be used
WINDOW_MIN = (820, 560)
_MAX_SIDE = 16384  # larger than any real display; a bigger saved value is a broken file
_OFFSCREEN = -30000  # Windows parks a minimized window at -32000,-32000


def window_state_path() -> Path:
    return alice_home() / "app-window.json"


def _number(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return int(v)


def clean_zoom(v: Any) -> float:
    """A zoom the page may ask for (ui.js ZOOM_MIN, ZOOM_MAX); anything else is 1."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        return 1.0
    return min(2.0, max(0.6, float(v)))


def _on_a_screen(x: int, y: int, width: int, screens: list[Any]) -> bool:
    """Is enough of the window's top edge on one of the screens to grab it: 100 px across and the title bar's height
    down from the top. A position on a monitor that was unplugged fails this."""
    for sc in screens:
        sx, sy, sw, sh = (_number(getattr(sc, k, None)) for k in ("x", "y", "width", "height"))
        if sx is None or sy is None or not sw or not sh:
            continue
        across = min(x + width, sx + sw) - max(x, sx)
        if across >= 100 and sy <= y <= sy + sh - 40:
            return True
    return False


def load_window_state(screens: list[Any] | None = None, path: Path | None = None) -> dict[str, Any]:
    """The window's size, position and maximized state from the last launch (#576).

    Missing or broken file: the defaults. Sizes below WINDOW_MIN are raised to it. The position is kept only when
    `screens` (pywebview's `webview.screens`) shows it on a connected display; otherwise x and y are None and
    pywebview centres the window, so it never opens out of sight."""
    out: dict[str, Any] = {"width": WINDOW_SIZE[0], "height": WINDOW_SIZE[1], "x": None, "y": None,
                           "maximized": False, "zoom": 1.0}
    try:
        data = json.loads((path or window_state_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    w, h = _number(data.get("width")), _number(data.get("height"))
    if w is not None and h is not None and 0 < w <= _MAX_SIDE and 0 < h <= _MAX_SIDE:
        out["width"], out["height"] = max(w, WINDOW_MIN[0]), max(h, WINDOW_MIN[1])
    x, y = _number(data.get("x")), _number(data.get("y"))
    if x is not None and y is not None and screens and _on_a_screen(x, y, out["width"], list(screens)):
        out["x"], out["y"] = x, y
    out["maximized"] = data.get("maximized") is True
    out["zoom"] = clean_zoom(data.get("zoom"))
    return out


def save_window_state(state: dict[str, Any], path: Path | None = None) -> bool:
    """Write the state next to the config; False (and nothing raised) when the folder can't be written."""
    target = path or window_state_path()
    keep = {k: state.get(k) for k in ("width", "height", "x", "y", "maximized", "zoom")}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(keep), encoding="utf-8")
        os.replace(tmp, target)
        return True
    except OSError:
        return False


def webview2_memory(win: Any, low: bool) -> None:
    """While the window sits minimized, ask WebView2 to give back memory (MemoryUsageTargetLevel.Low: caches dropped,
    pages paged out, ~half of its RAM); back to Normal when it is restored. Windows (Edge WebView2) only."""
    if sys.platform != "win32":
        return
    wv = getattr(getattr(getattr(win, "native", None), "browser", None), "webview", None)
    if wv is None:
        return
    from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level  # type: ignore
    from System import Action  # type: ignore

    def apply() -> None:
        core = wv.CoreWebView2
        if core is not None:
            core.MemoryUsageTargetLevel = Level.Low if low else Level.Normal

    wv.Invoke(Action(apply))


def page_zoom(win: Any, factor: float) -> bool:
    """Scale the page in the window as a browser's zoom does (#1609): WebView2's ZoomFactor on Windows, WebKit's
    pageZoom on macOS. False where the window has neither."""
    if sys.platform == "win32":
        wv = getattr(getattr(getattr(win, "native", None), "browser", None), "webview", None)
        if wv is None or "WebView2" not in type(wv).__name__:  # (MSHTML, where Edge's engine is missing, has none)
            return False
        from System import Action  # type: ignore

        def apply() -> None:  # on the window's own thread: even asking for ZoomFactor from another one locks both up
            wv.ZoomFactor = factor

        wv.BeginInvoke(Action(apply))
        return True
    if sys.platform == "darwin":
        from PyObjCTools import AppHelper  # type: ignore[import-not-found]
        from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

        view = getattr(BrowserView.instances.get(getattr(win, "uid", "")), "webview", None)
        if view is None or not view.respondsToSelector_("setPageZoom:"):  # macOS 11 and later
            return False
        AppHelper.callAfter(view.setPageZoom_, factor)
        return True
    return False


def _origin(url: str) -> str:
    from urllib.parse import urlsplit

    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}".lower()


def microphone_answer(asked: str, page: str) -> bool:
    """May this address have the microphone in ALICE's own window? Only the page the window was opened for, on this
    computer; anything else that got into the window may not."""
    own = _origin(page)
    return own.startswith("http://127.0.0.1:") and _origin(asked) == own


def allow_microphone(win: Any, page: Callable[[], str], answers: list[Any] | None = None) -> bool:
    """Windows: WebView2 asked "http://127.0.0.1:… wants to use your microphone" each time a window was opened, as its
    profile is a new one every time. The user already said yes by pressing the microphone in ALICE's own window, so ALICE
    answers for them: yes to `page()` (the address the window shows), no to every other address. Windows' own microphone
    setting still counts. Nothing is saved in the browser. On a Mac: _allow_microphone_mac. `answers` gets what a later
    browser of the same window needs to have called with it (WindowRest)."""
    if sys.platform == "darwin":
        return _allow_microphone_mac(win, page)
    if sys.platform != "win32":
        return False

    def asked(_sender: Any, args: Any) -> None:
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind as Kind  # type: ignore
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState as State  # type: ignore

        if args.PermissionKind != Kind.Microphone:
            return
        try:
            args.SavesInProfile = False
        except Exception:  # noqa: BLE001 - an older WebView2 saves nothing here anyway
            pass
        args.State = State.Allow if microphone_answer(str(args.Uri), page()) else State.Deny

    def ready(sender: Any, args: Any) -> None:
        if args.IsSuccess:
            sender.CoreWebView2.PermissionRequested += asked

    if answers is not None:
        def again(wv: Any) -> None:
            wv.CoreWebView2InitializationCompleted += ready

        answers.append(again)

    def hook() -> None:  # the window exists, its page isn't loaded yet
        wv = getattr(getattr(getattr(win, "native", None), "browser", None), "webview", None)
        if wv is not None and hasattr(wv, "CoreWebView2InitializationCompleted"):
            wv.CoreWebView2InitializationCompleted += ready

    try:
        win.events.before_show += hook
    except Exception:  # noqa: BLE001 - an older pywebview: the browser asks, as before
        log.warning("the window will ask for the microphone each time", exc_info=True)
        return False
    return True


_mac_pages: dict[str, Callable[[], str]] = {}  # window -> the address it shows; one answer serves every window
_MAC_ASKED = "webView:requestMediaCapturePermissionForOrigin:initiatedByFrame:type:decisionHandler:"


def _allow_microphone_mac(win: Any, page: Callable[[], str]) -> bool:
    """macOS (12 and later): WebKit asks the window's delegate who may have the microphone, and pywebview's has no answer,
    so "127.0.0.1 would like to use your microphone" came back at every opening (#1661). ALICE says yes for its own page
    and leaves everything else, the camera included, to that question. The system's own microphone setting for ALICE
    still counts. Called before the window opens: WebKit looks only once at what the delegate can answer."""
    try:
        import objc  # type: ignore[import-not-found]
        from webview.platforms.cocoa import BrowserView  # type: ignore[import-not-found]

        delegate = BrowserView.BrowserDelegate
        if not _mac_pages:
            if delegate.instancesRespondToSelector_(_MAC_ASKED):
                return False  # a pywebview that has an answer of its own

            def webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_(  # noqa: N802
                    _self: Any, view: Any, origin: Any, _frame: Any, kind: int, decide: Any) -> None:
                decide(_mac_decision(BrowserView.get_instance("webview", view), origin, kind))

            objc.classAddMethods(
                delegate, [webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_])
        _mac_pages[win.uid] = page
    except Exception:  # noqa: BLE001 - another pywebview or no WebKit: the system asks, as before
        log.warning("the window will ask for the microphone each time", exc_info=True)
        return False
    return True


def _mac_decision(shown: Any, origin: Any, kind: int) -> int:
    ask, grant, microphone = 0, 1, 1  # WKPermissionDecision and WKMediaCaptureType
    try:
        page = _mac_pages.get(getattr(shown, "uid", ""))
        asked = f"{origin.protocol()}://{origin.host()}:{origin.port()}"
        return grant if kind == microphone and page is not None and microphone_answer(asked, page()) else ask
    except Exception:  # noqa: BLE001 - WebKit ends the app when no decision is given
        log.warning("the microphone question could not be answered", exc_info=True)
        return ask


class WindowPage:
    """What the page may ask of its window (window.pywebview.api)."""

    def __init__(self, state: dict[str, Any]):
        self._state = state  # the window's, saved when it closes: the zoom is remembered with its size
        self._window: Any = None
        self._rest: WindowRest | None = None

    def rest(self) -> None:
        """`/free`: give the browser's memory back as soon as the window is minimized, not after the idle time."""
        if self._rest is not None:
            self._rest.soon()

    def zoom(self, factor: Any = 0) -> None:
        """Zoom the page to `factor`, or, with 0, to the choice from the last launch, and tell it (ui.js zoomIs): the
        zoom, or 0 when this window can't."""
        if self._window is None:
            return
        want = clean_zoom(factor) if factor else clean_zoom(self._state.get("zoom"))
        try:
            done = page_zoom(self._window, want)
        except Exception:  # noqa: BLE001 - an unzoomed window still works
            log.warning("the window could not zoom", exc_info=True)
            done = False
        if done:
            self._state["zoom"] = want
        run = getattr(self._window, "run_js", None) or self._window.evaluate_js  # run_js: pywebview 5.4 and later
        run(f"zoomIs({want if done else 0}, {'true' if factor else 'false'})")


class WindowRest:
    """Closes the browser of a window that has been minimized for a while, and opens it again with the window (#1175).

    A minimized WebView2 at its low memory level still kept six processes. Suspending it gave nothing more back. The page
    is asked first (window-rest.js): with something unsent, running or waiting for an answer in it, it stays. Windows
    with Edge WebView2 only; anywhere else, and with [resources] window_idle_close = 0, this does nothing."""

    ASK_AGAIN = 60.0
    ASK_SOON = 5.0

    def __init__(self, win: Any, url: Callable[[], str], after: float, on_browser: Callable[[Any], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.win, self.url, self.after, self.clock = win, url, after, clock
        self.on_browser = on_browser  # called with each new WebView2 before its page loads
        self.asleep = False
        self._was = ""
        self._since: float | None = None
        self._soon = 0.0  # until then a minimized window doesn't wait for `after` (soon)
        self._poke = threading.Event()
        self._over = False

    def start(self) -> bool:
        if sys.platform != "win32" or self.after <= 0:
            return False
        threading.Thread(target=self._loop, daemon=True, name="alice-window-rest").start()
        return True

    def poke(self) -> None:
        """The window came back: look at once."""
        self._poke.set()

    def soon(self) -> None:
        """The memory is wanted now: minimized, or minimized within the idle time from now, it rests at once."""
        self._soon = self.clock() + self.after
        self._poke.set()

    def stop(self) -> None:
        """The window has closed."""
        self._over = True
        self._poke.set()

    def _loop(self) -> None:
        while True:
            self._poke.wait(1.0)
            self._poke.clear()
            if self._over:
                return
            try:
                self.look()
            except Exception:  # noqa: BLE001 - saving memory is a nicety, never a reason for the window to fail
                if self._over:
                    return
                log.warning("the window's browser could not rest", exc_info=True)
                self._since = self.clock() + self.ASK_AGAIN

    def look(self) -> None:
        down = self._minimized()
        if self.asleep:
            if not down:
                self._since, self._soon = None, 0.0
                self._wake()
            return
        if not down:
            self._since = None
            return
        now = self.clock()
        if self._since is None:
            self._since = now
        soon = now < self._soon
        after = 0.0 if soon else self.after
        if now - self._since < after:
            return
        was = self.win.evaluate_js("typeof aliceRest === 'function' ? aliceRest() : ''")
        if not was or not isinstance(was, str):
            self._since = now - after + (self.ASK_SOON if soon else self.ASK_AGAIN)
            return
        self._sleep(was)

    def _minimized(self) -> bool:
        import ctypes

        form = getattr(self.win, "native", None)
        if form is None:
            return False
        return bool(ctypes.windll.user32.IsIconic(ctypes.c_void_p(form.Handle.ToInt64())))  # type: ignore[attr-defined]

    def _on_window(self, fn: Callable[[], None]) -> None:
        """On the window's own thread, and what goes wrong there is raised here."""
        from System import Action  # type: ignore

        went: list[BaseException] = []

        def run() -> None:
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - raised below: in the window's thread it would end the app
                went.append(e)

        self.win.native.Invoke(Action(run))
        if went:
            raise went[0]

    def _sleep(self, was: str) -> None:
        def close() -> None:
            form = self.win.native
            if not self._minimized() or "WebView2" not in type(form.browser.webview).__name__:
                return  # it came back while the page was answering
            old = form.browser.webview
            self._was, self.asleep = was, True
            form.browser.clear_user_data()  # closes the browser and deletes its throwaway profile
            form.Controls.Remove(old)
            old.Dispose()  # a second time does nothing

        self._on_window(close)

    def _wake(self) -> None:
        def open_again() -> None:
            from webview.platforms import winforms  # type: ignore

            form = self.win.native
            self.win.real_url = self.url()
            browser = _browser_with(self._start_script())(form, self.win, winforms.cache_dir)
            if self.on_browser is not None:
                self.on_browser(browser.webview)
            form.browser, form.webview = browser, browser.webview
            if form.ContainsFocus or type(form).ActiveForm == form:  # they opened it, and may type at once
                browser.webview.Focus()
            self.asleep, self._was = False, ""

        try:
            self._on_window(open_again)
        except Exception:  # noqa: BLE001 - an empty window helps nobody: it closes, and ALICE opens a new one when asked
            log.warning("the window's browser did not come back", exc_info=True)
            self.asleep = False
            self.win.destroy()

    def _start_script(self) -> str:
        """Run before the page's own scripts, on ALICE's address only: what the last page kept in its browser."""
        return ("(() => { if (window !== window.top || location.origin !== " + json.dumps(_origin(self.url())) + ") return;"
                " const was = " + self._was + ";"
                " if (sessionStorage.getItem('alice.rested')) return;"  # loaded again in the same browser: it has its own by now
                " try { for (const k in was.local) localStorage.setItem(k, was.local[k]);"
                " for (const k in was.session) sessionStorage.setItem(k, was.session[k]);"
                " sessionStorage.setItem('alice.rested', '1'); } catch (e) { /* storage is off */ }"
                " window.aliceWas = was; })();")


def _browser_with(script: str) -> Any:
    """pywebview's browser that runs `script` before anything on its page."""
    from System import Action  # type: ignore
    from System.Threading.Tasks import Task  # type: ignore
    from webview.platforms.edgechromium import EdgeChrome  # type: ignore

    class Browser(EdgeChrome):
        def on_webview_ready(self, sender: Any, args: Any) -> None:
            if not args.IsSuccess:
                return super().on_webview_ready(sender, args)
            ready = super().on_webview_ready  # loads the page: only once the script is in place
            sender.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(script).ContinueWith(
                Action[Task](lambda _t: ready(sender, args)), self.syncContextTaskScheduler)

    return Browser


def window_idle_close() -> float:
    """[resources] window_idle_close, in seconds."""
    from alice.resources import idle_seconds

    try:
        from alice.config import load_config

        return idle_seconds(load_config(), "window_idle_close")
    except Exception:  # noqa: BLE001 - a broken config: the default
        return idle_seconds(None, "window_idle_close")


class WindowTracker:
    """Follows a pywebview window's resized/moved/maximized/minimized/restored events.

    While the window is maximized or minimized its size and position are not the ones to restore, so only the flag
    changes and the last normal size and position stay for the next launch."""

    # Some backends fire "resized"/"moved" with the full-screen size before "maximized": a change this close before
    # it is undone, so the next launch doesn't remember the maximized size as the normal one.
    SETTLE = 1.0

    def __init__(self, state: dict[str, Any], clock: Callable[[], float] = time.monotonic,
                 on_minimized: Callable[[bool], None] | None = None):
        self.state = dict(state)
        self.minimized = False
        self._on_minimized = on_minimized
        self._clock = clock
        self._undo: list[tuple[float, dict[str, Any]]] = []

    def _change(self, **values: Any) -> None:
        now = self._clock()
        self._undo = [(t, old) for t, old in self._undo if now - t <= self.SETTLE]
        self._undo.append((now, {k: self.state[k] for k in values}))
        self.state.update(values)

    def resized(self, width: Any = None, height: Any = None) -> None:
        w, h = _number(width), _number(height)
        if w and h and not self.state["maximized"] and not self.minimized:
            self._change(width=w, height=h)

    def moved(self, x: Any = None, y: Any = None) -> None:
        x, y = _number(x), _number(y)
        if x is None or y is None or x <= _OFFSCREEN or y <= _OFFSCREEN:
            return
        if not self.state["maximized"] and not self.minimized:
            self._change(x=x, y=y)

    def maximized(self) -> None:
        now = self._clock()
        for t, old in reversed(self._undo):
            if now - t <= self.SETTLE:
                self.state.update(old)
        self._undo = []
        self.state["maximized"] = True
        if self.minimized:  # back from the taskbar at its maximized size: no "restored" comes then
            self.minimized = False
            self._tell(False)

    def minimized_(self) -> None:
        self.minimized = True
        self._tell(True)

    def _tell(self, down: bool) -> None:
        if self._on_minimized is not None:
            try:
                self._on_minimized(down)
            except Exception:  # noqa: BLE001 - saving memory is a nicety, never a reason for the window to fail
                pass

    def restored(self) -> None:
        # "restored" follows both un-maximizing and un-minimizing; a window restored from the taskbar to its
        # maximized size fires "maximized" again on the backends that report it.
        if self.minimized:
            self.minimized = False
            self._tell(False)
        else:
            self.state["maximized"] = False

    def attach(self, win: Any) -> None:
        events = getattr(win, "events", None)
        for name, handler in (("resized", self.resized), ("moved", self.moved), ("maximized", self.maximized),
                              ("minimized", self.minimized_), ("restored", self.restored)):
            event = getattr(events, name, None)
            if event is None:
                continue  # an older pywebview without this event
            try:
                event += handler
            except Exception:  # noqa: BLE001 - remembering the window is a nicety, never a reason not to open it
                continue


def _screens(webview: Any) -> list[Any]:
    try:
        return list(getattr(webview, "screens", None) or [])
    except Exception:  # noqa: BLE001 - some backends can't list displays before start()
        return []


NO_GPU = ("--disable-gpu", "--disable-gpu-compositing")


def window_gpu() -> bool:
    """[resources] window_gpu: may the desktop window draw on the graphics card (default false, #1175)."""
    try:
        from alice.config import load_config

        return (load_config().data.get("resources", {}) or {}).get("window_gpu", False) is True
    except Exception:  # noqa: BLE001 - a broken config: the default
        return False


def webview2_arguments(gpu: bool, current: str = "") -> str:
    """Browser switches for the window's WebView2 (WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS). Without the graphics card
    a chat window costs no graphics memory (~250 MB with it, #1175). The variable takes the place of the switches
    pywebview passes itself, so its own (no elastic overscroll) is kept; switches already in the variable stay."""
    flags = current.split()
    for f in ("--disable-features=ElasticOverscroll", *(() if gpu else NO_GPU)):
        if f not in flags:
            flags.append(f)
    return " ".join(flags)


def gaming() -> bool:
    """Is game/flight mode active (from core state file)? If so, the window must not come to front and steal focus."""
    try:
        from alice.core.service import read_state

        s = read_state()
        return bool(s.get("running")) and s.get("mode") == "flight"
    except Exception:  # noqa: BLE001
        return False


def hide_history() -> None:
    """The browser of ALICE's own windows writes the addresses it opened, with the key in them, to its history."""
    from alice.sandbox import hide_secrets

    hide_secrets()


def open_window(url: str, title: str = "ALICE", prefer: str = "auto",
                watch: Callable[[], str | None] | None = None, quiet: bool | None = None) -> str:
    """Opens the window and waits until it closes. Returns which method was used.

    If watch is given (window bound to the app in core), the window closes when core shuts down, and switches to the
    new address when core restarts.

    While a game is active (quiet), the window opens minimized to the taskbar: popping in front
    and backgrounding the game caused the user to die in-game."""
    quiet = gaming() if quiet is None else quiet
    if prefer in ("auto", "webview"):
        try:
            import webview  # pywebview

            # pywebview on Windows (WinForms) opens the icon with System.Drawing.Icon and crashes with
            # an uncatchable .NET error when given a .png; use .ico there.
            icon = Path(__file__).parent / "static" / ("alice.ico" if sys.platform == "win32" else "icon.png")
            # Let the page save files it makes, like a chat exported as Markdown (#573); pywebview refuses downloads
            # by default.
            settings = getattr(webview, "settings", None)
            if isinstance(settings, dict):
                settings["ALLOW_DOWNLOADS"] = True
            gpu = window_gpu()
            if sys.platform == "win32":
                key = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
                os.environ[key] = webview2_arguments(gpu, os.environ.get(key, ""))
            saved = load_window_state(_screens(webview))
            place: dict[str, Any] = {}
            if saved["x"] is not None:
                place.update(x=saved["x"], y=saved["y"])
            if saved["maximized"] and not quiet:
                place["maximized"] = True

            def minimized(down: bool) -> None:
                if not down:
                    rest.poke()
                if not rest.asleep:
                    webview2_memory(win, down)

            tracker = WindowTracker(saved, on_minimized=minimized)
            page = WindowPage(tracker.state)
            win = webview.create_window(title, url, width=saved["width"], height=saved["height"], min_size=WINDOW_MIN,
                                        background_color="#16161a", minimized=quiet, js_api=page, **place)
            page._window = win
            tracker.attach(win)
            shown = {"url": url}  # follows the core to its new address
            answers: list[Any] = []
            allow_microphone(win, lambda: shown["url"], answers)
            rest = WindowRest(win, lambda: shown["url"], window_idle_close(),
                              on_browser=lambda wv: [answer(wv) for answer in answers])
            page._rest = rest

            def load(new: str) -> None:
                shown["url"] = new
                if not rest.asleep:  # else it opens there when the window comes back
                    win.load_url(new)

            if watch is not None:
                _watch(watch, win.destroy, load)
            rest.start()
            kwargs = {"icon": str(icon)} if icon.exists() else {}
            try:
                try:
                    webview.start(**kwargs)
                except TypeError:
                    webview.start()
            finally:
                rest.stop()
                save_window_state(tracker.state)
            return "webview"
        except ImportError:
            if prefer == "webview":
                raise
    if prefer in ("auto", "app"):
        for exe in _browser_candidates():
            profile = alice_home() / "app-window"
            profile.mkdir(parents=True, exist_ok=True)
            hide_history()
            # The address of an app-mode window cannot be changed externally: when the core restarts, the window
            # is closed and reopened with the new address.
            box: dict[str, Any] = {"url": url, "next": None, "proc": None}

            def relaunch(u: str, box: dict[str, Any] = box) -> None:
                box["next"] = u
                box["proc"].terminate()

            if watch is not None:
                _watch(watch, lambda box=box: box["proc"].terminate(), relaunch)
            # Linux: the app window keeps no passwords, so skip the desktop keyring (without one Chromium printed
            # "freedesktop_secret_key_provider ... Get(Label) failed" and DBus portal errors into the terminal, which
            # read like ALICE had crashed). Its own stderr chatter is dropped for the same reason.
            extra = ["--password-store=basic"] if sys.platform.startswith("linux") else []
            quiet_io = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if sys.platform.startswith("linux") else {}
            while True:
                box["proc"] = subprocess.Popen([exe, f"--app={once.address(box['url'])}", "--window-size=1320,880",
                                                f"--user-data-dir={profile}", "--no-first-run",
                                                "--no-default-browser-check", *extra,
                                                *(() if window_gpu() else NO_GPU)]
                                               + (["--start-minimized"] if quiet else []), **quiet_io)
                box["proc"].wait()
                if not box["next"]:
                    return "app"
                box["url"], box["next"] = box["next"], None
    webbrowser.open(once.address(url))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass  # Ctrl+C: shut down quietly
    return "browser"


def _xdg_dir(env: str, default: str) -> Path:
    v = os.environ.get(env, "").strip()
    return Path(v) if v else Path.home() / default


def _desktop_dir() -> Path | None:
    """The user's desktop folder on Linux (localised names like ~/Masaüstü come from user-dirs.dirs)."""
    try:
        r = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5, check=False)
        p = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        p = None
    if p is None:
        p = Path.home() / "Desktop"
    # xdg-user-dir prints $HOME when no desktop is configured: never drop a launcher straight into the home folder.
    return p if p.is_dir() and p != Path.home() else None


def _exec_arg(p: PurePath) -> str:
    """One argument for a Desktop Entry Exec line. The spec unescapes the value twice: first as a string (\\\\ -> \\),
    then as a quoted argument (\\" \\$ \\` \\\\), and a bare % starts a field code, so a literal one is %%."""
    s = str(p).replace("%", "%%")
    if any(c in s for c in " \t\n\r=\"'\\$`<>~|&;*?#()"):
        s = '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`") + '"'
    # The string-level escape on top of the argument-level one; a raw newline would end the Exec line.
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def _string_value(p: PurePath) -> str:
    """A Desktop Entry string value: backslash and control characters escaped (\\\\, \\n, \\t, \\r)."""
    return str(p).replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")


def linux_desktop_entry(python: PurePath, icon: PurePath) -> str:
    """The freedesktop launcher. Exec uses the venv's Python directly so it works without the venv on PATH."""
    return ("[Desktop Entry]\nType=Application\nName=ALICE\n"
            "Comment=Artificial Logic and Intelligence Computation Engine\n"
            f"Exec={_exec_arg(python)} -m alice app\nIcon={_string_value(icon)}\nTerminal=false\n"
            "Categories=Utility;Development;\nStartupWMClass=ALICE\n")


def _create_linux_shortcut() -> list[Path]:
    from alice import runtime

    icon = Path(__file__).parent / "static" / "icon.png"
    text = linux_desktop_entry(runtime.python(), icon)
    made = []
    apps = _xdg_dir("XDG_DATA_HOME", ".local/share") / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    targets = [apps / "alice.desktop"]
    desk = _desktop_dir()
    if desk is not None:
        targets.append(desk / "alice.desktop")
    for p in targets:
        p.write_text(text, encoding="utf-8")
        p.chmod(0o755)  # GNOME/KDE only run desktop-folder launchers that are executable
        made.append(p)
        if p.parent == desk and shutil.which("gio"):
            # GNOME also wants the launcher marked trusted, otherwise it shows "Untrusted application launcher".
            subprocess.run(["gio", "set", str(p), "metadata::trusted", "true"], capture_output=True, check=False,
                           timeout=5)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(apps)], capture_output=True, check=False, timeout=15)
    return made


def mac_launcher_script(python: str) -> str:
    """AppleScript of the ALICE.app launcher: start the app in the background with this Python."""
    cmd = f"{shlex.quote(python)} -m alice app > /dev/null 2>&1 &"
    return f"do shell script {json.dumps(cmd)}"


def compile_mac_app(app: Path, script: str) -> Path:
    """Make an AppleScript applet bundle (ALICE.app) that runs `script`. Also used by the .dmg build
    (installer/macos/build_dmg.py), so the shortcut and the downloadable app are made the same way."""
    exe = shutil.which("osacompile")
    if not exe:
        raise RuntimeError(_("osacompile not found"))
    app.parent.mkdir(parents=True, exist_ok=True)
    # One -e per line: osacompile reads each -e as one line of the script.
    lines = [a for line in script.splitlines() for a in ("-e", line)]
    r = subprocess.run([exe, "-o", str(app), *lines], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip() or _("could not create the shortcut"))
    return app


def _create_mac_shortcut() -> list[Path]:
    return [compile_mac_app(Path.home() / "Applications" / "ALICE.app", mac_launcher_script(sys.executable))]


def create_shortcut() -> list[Path]:
    """Place an ALICE shortcut that opens the app without a console.

    Windows: Desktop and Start menu (also finds a Desktop moved to OneDrive; with the Start menu entry it can be opened
    by pressing the Windows key and typing "ALICE"). Linux: the application menu (~/.local/share/applications) and the
    desktop folder when there is one. macOS: a small ALICE.app in ~/Applications (found by Spotlight and Launchpad)."""
    if sys.platform.startswith("linux"):
        return _create_linux_shortcut()
    if sys.platform == "darwin":
        return _create_mac_shortcut()
    if sys.platform != "win32":
        raise RuntimeError(_("creating a shortcut works on Windows, Linux and macOS for now"))
    pyw = Path(sys.executable).with_name("pythonw.exe")
    target = pyw if pyw.exists() else Path(sys.executable)
    from alice import winlauncher

    # alice-app.exe: a pythonw.exe copy named "ALICE" with its icon (#1198); made here for the installer and source installs
    target = winlauncher.ensure().get("app") or target
    icon = Path(__file__).parent / "static" / "alice.ico"
    ps = (
        "foreach($f in 'Desktop','Programs'){"
        "$d=[Environment]::GetFolderPath($f);if(-not $d){continue};$p=Join-Path $d 'ALICE.lnk';"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
        f"$s.TargetPath='{target}';$s.Arguments='-m alice app';$s.WorkingDirectory='{Path.home()}';"
        f"$s.IconLocation='{icon}';$s.Description='ALICE';$s.Save();Write-Output $p}}"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True, text=True)
    links = [Path(line.strip()) for line in r.stdout.splitlines() if line.strip()]
    # ALICE's AppUserModelID on the shortcut and in the registry: toasts and Settings > Notifications say "ALICE"
    # (#1198). Without it the shortcut still opens ALICE, so a failure here is not an error.
    from alice import winident

    winident.register()
    winident.stamp_shortcut(links)
    # Windows caches icons; if we do not refresh, the Start menu keeps showing the old icon.
    try:
        subprocess.run(["ie4uinit.exe", "-show"], capture_output=True, check=False, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass  # the old icon stays until the cache refreshes
    return links
