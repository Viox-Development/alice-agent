"""The practice desk: its windows, how they stand, and what a user sitting at it does.

Everything on it belongs to the run. A backdrop covers the user's own windows, so no picture of them goes to a model, and
on Windows an input that would land outside the practice windows is refused and counted (`Fence`).
"""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from tests.temp_folders import script_folder

HERE = Path(__file__).resolve().parent
SCRIPTS = [HERE / "pages" / f for f in ("kit.js", "scenes.js", "time.js", "apart.js")]
ROOT = HERE.parents[1]
WORDS = "ALICE'in ekran testi sürüyor.\nDurdurmak için iki kez Esc'ye bas."


class Screen:
    """How the practice windows stand now, as they tell it themselves."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []
        self.said: list[str] = []  # what the user said while ALICE worked
        self.stopped = self.ended = 0.0  # when the user said "dur", and when the turn was over
        self._rects: dict[int, dict[str, Any]] = {}
        self._were: deque[tuple[float, dict[int, dict[str, Any]]]] = deque(maxlen=400)  # (when, how the things stood from then on)
        self.origin: dict[int, tuple[float, float, float]] = {}  # window -> left, top, scale
        self.pids: dict[int, int] = {}  # window -> its process
        self.changed = threading.Condition()

    @property
    def rects(self) -> dict[str, Any]:
        return {k: v for rows in list(self._rects.values()) for k, v in rows.items()}

    def take(self, win: int, row: dict[str, Any]) -> None:
        with self.changed:
            ev = row["ev"]
            if ev == "state":
                self.state.update(row["state"])
            elif ev == "rects":
                self._rects = {**self._rects, win: {k: (win, *v) for k, v in row["rects"].items()}}
                self._were.append((time.monotonic(), self._rects))
            elif ev == "origin":
                self.origin[win] = (row["x"], row["y"], row["k"])
            if ev != "rects":
                self.events.append({**row, "win": win})
            self.changed.notify_all()

    def then(self, at: float) -> Screen:
        """How the things stood at that moment (monotonic)."""
        old = Screen()
        with self.changed:
            old._rects = next((rects for t, rects in reversed(self._were) if t <= at), {})
            old.origin = dict(self.origin)
        return old

    def visible(self, name: str) -> bool:
        return name in self.rects and bool(self.rects[name][5])

    def covered(self, name: str) -> bool:
        """Does another program's window lie over it? (A page knows by itself what lies over its things, a program doesn't.)"""
        pid = self.pids.get(self.rects[name][0]) if name in self.rects else None
        if pid is None or sys.platform != "win32":
            return False
        from ctypes import byref, windll, wintypes

        there = wintypes.DWORD()
        windll.user32.WindowFromPoint.argtypes = [wintypes.POINT]
        windll.user32.WindowFromPoint.restype = wintypes.HWND
        windll.user32.GetWindowThreadProcessId(wintypes.HWND(windll.user32.WindowFromPoint(wintypes.POINT(*self.place(name)))), byref(there))
        return there.value != pid

    def name(self, thing: str) -> str:
        return str(self.rects[thing][6])

    def place(self, what: Any, wait: float = 5.0) -> tuple[int, int]:
        """Where a thing is on the screen, in pixels. `what`: its id, or (id, x, y) with parts of its width and height."""
        name, fx, fy = (what, 0.5, 0.5) if isinstance(what, str) else what
        end = time.monotonic() + wait
        while name not in self.rects and time.monotonic() < end:
            time.sleep(0.03)
        win, x, y, w, h, *_ = self.rects[name]
        left, top, k = self.origin.get(win, (0.0, 0.0, 1.0))
        return round((left + x + w * fx) * k), round((top + y + h * fy) * k)

    def wrong(self, right: tuple[str, ...], since: float) -> tuple[list[str], int]:
        """The things that were pressed and should not have been, and how many presses met nothing at all."""
        hits = [e["id"] for e in self.events if e["ev"] == "hit" and e["t"] >= since]
        return ([h for h in hits if not any(fnmatch.fnmatchcase(h, p) for p in map(_plain, right))],
                sum(e["ev"] == "miss" and e["t"] >= since for e in self.events))


def _plain(pattern: str) -> str:
    return pattern.replace("[", "[[]")


# ------------------------------------------------------------------ windows
class Program:
    """A window of evals/screen/windows.py."""

    def __init__(self, screen: Screen, win: int, scene: str, data: dict[str, Any]) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
        self.p = subprocess.Popen([sys.executable, "-m", "evals.screen.windows", scene, json.dumps(data)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env, cwd=ROOT)
        self.title = str(data.get("title") or {"maze": "Labirent", "easel": "Çizim"}.get(scene, ""))
        self.up = threading.Event()

        def read() -> None:
            for line in self.p.stdout or ():
                row = json.loads(line)
                if row["ev"] == "up":
                    screen.pids[win] = int(row.get("pid") or self.p.pid)
                    self.up.set()
                screen.take(win, row)
        threading.Thread(target=read, daemon=True).start()

    def user(self, what: Any) -> None:
        self.p.stdin.write(json.dumps(what) + "\n")  # type: ignore[union-attr]
        self.p.stdin.flush()  # type: ignore[union-attr]

    @property
    def pids(self) -> set[int]:
        return {self.p.pid}

    def close(self) -> None:
        self.p.kill()
        self.p.wait(5)


def browser() -> Path | None:
    places = [Path(os.environ.get(v, "C:/"), *p) for v in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")
              for p in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"))]
    if sys.platform != "win32":
        import shutil

        places = [Path(p) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge") if (p := shutil.which(n))]
        places += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    return next((p for p in places if p.exists()), None)


class Server(ThreadingHTTPServer):
    request_queue_size = 64  # five by default: while the runner starts the next window, a sixth request was refused


class Page:
    """A page in a browser of its own: a fresh profile, nothing of the user's."""

    profile = ""

    def __init__(self, screen: Screen, win: int, scene: str, data: dict[str, Any]) -> None:
        self.title = f"Deneme {win + 1}"
        self.up = threading.Event()
        inbox: list[Any] = []
        page, had = self, set[int]()

        class Site(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                kind, body = "text/html", b""
                if self.path == "/cmd":
                    kind, body = "application/json", json.dumps(inbox.pop(0) if inbox else None).encode()
                elif script := next((f for f in SCRIPTS if self.path == f"/{f.name}"), None):
                    kind, body = "text/javascript", script.read_bytes()
                elif self.path == "/":
                    text = (HERE / "pages" / "page.html").read_text(encoding="utf-8")
                    body = (text.replace("__TITLE__", page.title).replace("__SCENE__", scene)
                            .replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))).encode()
                self.send_response(200 if body else 404)
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                row = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if (n := row.pop("n", 0)) not in had:  # told again, because only the answer to it got lost
                    had.add(n)
                    screen.take(win, row)
                    if row["ev"] == "up":
                        page.up.set()
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_a: Any) -> None:
                pass
        self.inbox = inbox
        self.site = Server(("127.0.0.1", 0), Site)
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        exe = browser()
        if exe is None:
            raise SystemExit("no Chrome or Edge on this computer")
        Page.profile = Page.profile or str(script_folder("alice-screen-browser-"))
        self.p = subprocess.Popen([str(exe), f"--app=http://127.0.0.1:{self.site.server_port}/", f"--user-data-dir={Page.profile}", "--no-first-run",
                                   "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-features=Translate",
                                   "--window-position=40,20", "--window-size=960,660"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def user(self, what: Any) -> None:
        self.inbox.append(what)

    @property
    def pids(self) -> set[int]:
        return {self.p.pid}

    def close(self) -> None:
        self.p.kill()
        self.p.wait(5)
        self.site.shutdown()
        self.site.server_close()


class Folder:
    """A folder of the run's own, open in Windows' own Explorer. What is in it is read from the disk."""

    def __init__(self, screen: Screen, win: int, _scene: str, data: dict[str, Any]) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="deneme-"))
        for name in data["names"]:
            (self.dir / name).write_text("deneme\n", encoding="utf-8")
        self.title, self.up, self.hwnd, self._open = self.dir.name, threading.Event(), 0, True
        subprocess.Popen(["explorer.exe", str(self.dir)])

        def watch() -> None:
            from alice import uia

            uia.ready()
            from pywinauto import Desktop

            seen: list[str] = []
            while self._open:
                names = sorted(p.name for p in self.dir.iterdir())
                if names != seen:
                    seen = names
                    screen.take(win, {"ev": "state", "t": time.time(), "state": {"files": names}})
                if self.hwnd:
                    try:
                        rects = {}
                        for el in Desktop(backend="uia").window(handle=self.hwnd).descendants(control_type="ListItem"):
                            r, name = el.rectangle(), str(el.element_info.name)
                            rects[f"file:{name if name.endswith('.txt') else name + '.txt'}"] = [r.left, r.top, min(r.width(), 160), r.height(), True, name]
                        screen.take(win, {"ev": "rects", "rects": rects})
                        self.up.set()
                    except Exception:  # noqa: BLE001 - it is being drawn, or was closed
                        pass
                time.sleep(0.2)
        threading.Thread(target=watch, daemon=True).start()

    def user(self, what: Any) -> None:
        pass

    @property
    def pids(self) -> set[int]:
        return set()  # Explorer is also the user's desktop: this window is known by its handle

    def close(self) -> None:
        self._open = False
        if self.hwnd:
            import ctypes

            ctypes.windll.user32.PostMessageW(self.hwnd, 0x10, 0, 0)  # WM_CLOSE, this window alone
        import shutil

        time.sleep(0.5)
        shutil.rmtree(self.dir, ignore_errors=True)


KINDS: dict[str, Any] = {"window": Program, "page": Page, "folder": Folder}


def _on_top(hwnd: int, front: bool = True) -> None:
    """Over every ordinary window, where it is."""
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    if not u32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-1), 0, 0, 0, 0, 0x3 if front else 0x13):  # HWND_TOPMOST; NOACTIVATE
        raise RuntimeError("a practice window could not be put on top")
    if front:
        u32.SetForegroundWindow(wintypes.HWND(hwnd))


def _top_windows() -> list[tuple[int, int, str]]:
    """Windows: (handle, process, title) of every window there is."""
    import ctypes
    from ctypes import wintypes

    u32, out = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd: Any, _l: Any) -> bool:
        if u32.IsWindowVisible(hwnd):
            pid, buf = wintypes.DWORD(), ctypes.create_unicode_buffer(256)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            u32.GetWindowTextW(hwnd, buf, 256)
            out.append((int(hwnd), int(pid.value), buf.value))
        return True
    u32.EnumWindows(each, 0)
    return out


class Fence:
    """Windows: ALICE's inputs reach the practice windows and nothing else. What would have gone elsewhere is counted."""

    def __init__(self) -> None:
        self.pids: set[int] = set()
        self.handles: set[int] = set()
        self.outside: list[str] = []

    def put_up(self) -> None:
        """Round the lowest functions that send an input, so it holds whichever tool sends it."""
        if sys.platform != "win32":
            return
        from alice.modes import own
        from alice.modes.own.hand import Hand
        from alice.tools import computer, pace
        from alice.tools.base import ToolError

        pg = computer._pyautogui()

        def pointed(fn: Any, what: str) -> Any:
            def go(*a: Any, **kw: Any) -> Any:
                x, y = (a[0], a[1]) if len(a) >= 2 and what != "scroll" else pg.position()
                if x is not None and not self.inside((int(x), int(y))):
                    self.outside.append(what)
                    raise ToolError("nothing was sent: that place is outside the windows of this task")
                return fn(*a, **kw)
            return go

        def typed(fn: Any, what: str) -> Any:
            def go(*a: Any, **kw: Any) -> Any:
                if not self.inside(None, own.current()):
                    self.outside.append(what)
                    raise ToolError("nothing was sent: no window of this task has the keyboard")
                if what == "keys" and a and any(k in ("win", "winleft", "winright") for k in computer.split_keys(str(a[0]), computer.KEY_NAMES)):
                    self.outside.append(what)
                    raise ToolError("nothing was sent: the Windows key is not part of this task")
                return fn(*a, **kw)
            return go
        for name in ("click", "mouseDown", "scroll", "dragTo"):
            setattr(pg, name, pointed(getattr(pg, name), name))
        pace.every_move = pointed(pace.every_move, "dragTo")
        window = Hand._window

        def hers(hand: Any, x: int, y: int) -> int:
            """The mouse of her own asks here which window is at a point, whatever it does there."""
            if not self.inside((int(x), int(y))):
                self.outside.append("own mouse")
                raise ToolError("nothing was sent: that place is outside the windows of this task")
            return window(hand, x, y)
        Hand._window = hers  # type: ignore[method-assign]
        for name in ("press_keys", "press_keys_game", "hold_keys"):
            setattr(computer, name, typed(getattr(computer, name), "keys"))
        for name in ("send_unicode", "type_text"):
            setattr(computer, name, typed(getattr(computer, name), "text"))

    def inside(self, at: tuple[int, int] | None, hand: Any = None) -> bool:
        """At this point; without one, where the keys go: `hand`'s window, or the one in front."""
        import ctypes
        from ctypes import wintypes

        from alice.modes.drive import _window_at

        found = _window_at(at) if at is not None or hand is None else (hand.keyboard_window(), "")
        if found is None or not found[0]:
            return False
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(found[0]), ctypes.byref(pid))
        return found[0] in self.handles or pid.value in self.pids


class Desk:
    """The windows of one job after another, and the user of the story."""

    def __init__(self, cover: bool = True) -> None:
        self.fence = Fence()
        self.screen = Screen()
        self.windows: list[Any] = []
        self.over = threading.Event()  # this job is over: the user of the story does nothing more
        self.send: Callable[[str], Any] = lambda words: None  # what the user types into ALICE Live
        self.simulated = False  # the hand on the mouse is the story's, not the real user's
        self.back = Program(Screen(), 0, "backdrop", {"area": self._area(), "words": WORDS}) if cover else None
        if self.back is not None:
            self.back.up.wait(15)
            if sys.platform == "win32":
                time.sleep(0.3)
                _on_top(next(h for h, p, _t in _top_windows() if p == self.back.p.pid), front=False)

    def covered(self) -> bool:
        """Windows: is nothing to be seen but the backdrop? Asked before any picture is made."""
        from alice.tools.imaging import screen_capture

        time.sleep(0.5)
        self.fence.pids = set(self.back.pids) if self.back is not None else set()
        with screen_capture() as sct:
            monitors = list(sct.monitors[1:])
        return all(self.fence.inside((m["left"] + round(m["width"] * (i + 0.5) / 24), m["top"] + round(m["height"] * (j + 0.5) / 24)))
                   for m in monitors for i in range(24) for j in range(24))

    @staticmethod
    def _area() -> list[int]:
        from alice.tools.computer import _dpi_aware
        from alice.tools.imaging import screen_capture

        _dpi_aware()
        with screen_capture() as sct:
            m = sct.monitors[0]
        return [m["left"], m["top"], m["width"], m["height"]]

    def open(self, windows: list[tuple[str, str, dict[str, Any]]]) -> Screen:
        self.over.clear()
        self.screen = screen = Screen()
        before = {h for h, _p, _t in _top_windows()} if sys.platform == "win32" else set()
        for n, (kind, scene, data) in enumerate(windows):
            win = KINDS[kind](screen, n, scene, data)
            self.windows.append(win)
            if sys.platform == "win32":
                self._raise(win, before)
            if not win.up.wait(40):
                raise RuntimeError(f"the practice window '{scene}' did not open")
        self.fence.pids = {p for w in [*self.windows, *([self.back] if self.back else [])] for p in w.pids}
        self.fence.handles = {w.hwnd for w in self.windows if isinstance(w, Folder)}
        self._find_pages()
        time.sleep(0.4)
        if any(isinstance(w, Page) and w.p.poll() is not None for w in self.windows):
            raise RuntimeError("a practice window has closed by itself")
        screen.events.clear()
        return screen

    def _raise(self, win: Any, before: set[int]) -> None:
        """Over the backdrop, which is over everything else."""
        import ctypes

        end = time.monotonic() + 40
        while time.monotonic() < end:
            for hwnd, pid, title in _top_windows():
                if hwnd not in before and (pid in win.pids or isinstance(win, Folder) and win.title in title):
                    if isinstance(win, Folder):
                        ctypes.windll.user32.MoveWindow(hwnd, 80, 60, 1000, 600, True)
                        win.hwnd = hwnd
                    _on_top(hwnd)
                    return
            time.sleep(0.1)
        raise RuntimeError("the practice window did not come up")

    def _find_pages(self) -> None:
        """A page learns where it is on the screen from the first move of the mouse over it."""
        import pyautogui

        for n, w in enumerate(self.windows):
            for i in range(12):
                if not isinstance(w, Page) or n in self.screen.origin:
                    break
                pyautogui.moveTo(500 + i * 7, 600 + i * 3)
                time.sleep(0.25)
            else:
                raise RuntimeError("the page does not see the mouse")
        pyautogui.moveTo(30, 400)
        front = self.windows[-1]
        if isinstance(front, Page):  # the user was just here: a press on its empty heading
            left, top, k = self.screen.origin[len(self.windows) - 1]
            pyautogui.click(round((left + 800) * k), round((top + 24) * k))
            time.sleep(0.2)

    def close(self) -> None:
        self.over.set()
        for w in self.windows:
            try:
                w.close()
            except Exception:  # noqa: BLE001 - it is gone already
                pass
        self.windows.clear()

    def put_away(self) -> None:
        self.close()
        if self.back is not None:
            self.back.close()

    # ------------------------------------------------------------------ the user of the story
    def until(self, true: Callable[[Screen], bool], wait: float) -> bool:
        end = time.monotonic() + wait
        while time.monotonic() < end and not self.over.is_set():
            try:
                if true(self.screen):
                    return True
            except (KeyError, IndexError):
                pass  # not told yet
            with self.screen.changed:
                self.screen.changed.wait(0.05)
        return False

    def sleep(self, seconds: float) -> None:
        self.over.wait(seconds)

    def say(self, words: str) -> None:
        if not self.over.is_set():
            self.screen.said.append(words)
            self.send(words)

    def stop(self) -> None:
        if not self.over.is_set():
            self.screen.stopped = time.time()
            self.send("dur")

    def hand(self, what: Any, seconds: float = 2.0) -> None:
        """The user takes the mouse, does something in the window themselves, and lets go. ALICE can't tell this from a real
        hand: it reaches her where the system would report it."""
        import pyautogui

        from alice.modes.drive import monitor

        self.simulated = True
        end, n = time.monotonic() + seconds, 0
        while time.monotonic() < end and not self.over.is_set():
            n += 1
            x, y = 300 + 40 * (n % 5), 560 + 10 * (n % 3)
            pyautogui.moveTo(x, y, _pause=False)
            monitor.mouse(x, y)
            if n == 6:
                self.windows[0].user(what)
            time.sleep(0.06)
