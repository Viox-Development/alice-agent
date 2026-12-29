"""Quick bar: a small ALICE box opened with a hotkey regardless of what program you are in.

  Ctrl+Alt+A  quick bar (type or hold the mic button to talk)
  Ctrl+Alt+S  select screen region and ask (error message, Unity console...)
  Ctrl+Alt+C  explain clipboard text (a copied error)

Runs in the background with its own local server and agent; the window opens in Edge/Chrome
address-bar-less app mode, so opening it is instantaneous. Hotkeys can be changed in config
under [quick]. If core (alice core run) is running, it starts alongside it.
"""

from __future__ import annotations

import base64
import io
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from alice.config import Config, alice_home
from alice.i18n import _
from alice.keyfile import write_private

IDLE_NEW = 600  # if unused for this many seconds, quick bar opens with a new conversation

EXPLAIN_CLIPBOARD = "Briefly explain this, which I copied to the clipboard; if it's an error, tell me the cause and the fix:\n\n{text}"

_PICKING = threading.Lock()  # one region picker at a time


def screen_size() -> tuple[int, int]:
    if sys.platform == "win32":
        try:
            import ctypes

            u = ctypes.windll.user32  # type: ignore[attr-defined]
            return u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        except (OSError, AttributeError):
            pass  # user32 unavailable: use the fallback size
    if sys.platform == "darwin":
        try:
            from AppKit import NSScreen  # type: ignore[import-not-found]

            size = NSScreen.mainScreen().frame().size  # in points, the screen pywebview puts a window on
            return int(size.width), int(size.height)
        except (ImportError, AttributeError):
            pass  # no pyobjc, or no screen: use the fallback size
    return 1920, 1080


def png_b64(img, max_width: int = 1600) -> str:
    if img.width > max_width:
        img = img.resize((max_width, int(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def select_region():
    """Dim the screen, let the user select a region with mouse. Returns PIL image of selected region (Esc = None)."""
    import tkinter as tk

    from alice.tools.imaging import screen_capture
    from PIL import Image, ImageEnhance, ImageTk

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except (OSError, AttributeError):
            pass  # not Windows or already set: keep the default
    with screen_capture() as s:
        mon = s.monitors[0]  # all monitors
        shot = s.grab(mon)
        full = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    result: dict[str, Any] = {}
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"{mon['width']}x{mon['height']}+{mon['left']}+{mon['top']}")
    dim = ImageTk.PhotoImage(ImageEnhance.Brightness(full).enhance(0.55))
    canvas = tk.Canvas(root, width=mon["width"], height=mon["height"], highlightthickness=0, cursor="crosshair")
    canvas.pack()
    canvas.create_image(0, 0, image=dim, anchor="nw")
    canvas.create_text(mon["width"] // 2, 60 if sys.platform == "darwin" else 30, text=_("Select the area you want to ask about · Esc to cancel"), fill="white",
                       font=("Segoe UI", 14))
    rect = {"id": None, "x": 0, "y": 0, "bright": None, "photo": None}

    def down(e):
        rect["x"], rect["y"] = e.x, e.y

    def move(e):
        x0, y0, x1, y1 = min(rect["x"], e.x), min(rect["y"], e.y), max(rect["x"], e.x), max(rect["y"], e.y)
        for k in ("id", "bright"):
            if rect[k] is not None:
                canvas.delete(rect[k])
        if x1 - x0 > 2 and y1 - y0 > 2:
            rect["photo"] = ImageTk.PhotoImage(full.crop((x0, y0, x1, y1)))
            rect["bright"] = canvas.create_image(x0, y0, image=rect["photo"], anchor="nw")
        rect["id"] = canvas.create_rectangle(x0, y0, x1, y1, outline="#d97757", width=2)

    def up(e):
        x0, y0, x1, y1 = min(rect["x"], e.x), min(rect["y"], e.y), max(rect["x"], e.x), max(rect["y"], e.y)
        if x1 - x0 > 8 and y1 - y0 > 8:
            result["img"] = full.crop((x0, y0, x1, y1))
        root.destroy()

    canvas.bind("<ButtonPress-1>", down)
    canvas.bind("<B1-Motion>", move)
    canvas.bind("<ButtonRelease-1>", up)
    root.bind("<Escape>", lambda e: root.destroy())
    root.focus_force()
    if sys.platform == "darwin":
        _close_on_esc_mac(root)
    root.mainloop()
    return result.get("img")


def _close_on_esc_mac(root: Any) -> None:
    """macOS gives a window without a title bar no keyboard, so <Escape> never reached the picker and it stayed over the
    screen. The key itself is asked for instead, 30 times a second; that needs no permission."""
    import ctypes

    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        down = cg.CGEventSourceKeyState
    except (OSError, AttributeError):
        return  # a click without a drag closes it too
    down.restype, down.argtypes = ctypes.c_bool, [ctypes.c_int32, ctypes.c_uint16]

    def look() -> None:
        if down(0, 53):  # the session's keys, Esc
            root.destroy()
        else:
            root.after(33, look)

    look()


def read_clipboard() -> str:
    try:
        import pyperclip

        return pyperclip.paste() or ""
    except Exception:
        pass  # no clipboard access: start empty
    try:
        import tkinter as tk

        r = tk.Tk()
        r.withdraw()
        try:
            return r.clipboard_get()
        finally:
            r.destroy()
    except Exception:
        return ""


class QuickBar:
    def __init__(self, cfg: Config, cwd: Path | None = None, state=None):
        from alice.app.server import AppServer, AppState, start_mode

        self.cfg = cfg
        q = cfg.data.get("quick", {})
        from alice.app import live

        self.hotkeys = {"open": q.get("hotkey", "<ctrl>+<alt>+a"), "region": q.get("region_hotkey", "<ctrl>+<alt>+s"),
                        "clipboard": q.get("clipboard_hotkey", "<ctrl>+<alt>+c"), "live": live.hotkey(cfg)}
        self.state = state or AppState(cfg, cwd or Path.home(), start_mode(cfg))
        self.server = AppServer(self.state, owns_state=state is None).start()
        self.last_open = 0.0
        self._listener = None
        self.hotkey_problem = ""
        self.launcher = self._launch
        self.live_launcher = live.launch
        self._write_url()

    def _write_url(self) -> None:
        """Let `alice quick --open` (a desktop shortcut on Wayland) find this running quick bar."""
        try:
            path = url_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            write_private(path, self.url)  # the URL carries the token
        except OSError:
            pass  # only the Wayland shortcut path needs it

    @property
    def url(self) -> str:
        port = self.server.httpd.server_address[1]
        return f"http://127.0.0.1:{port}/quick?t={self.state.token}"

    def open(self, text: str = "", image: str | None = None, autosend: bool = False, listen: bool = False) -> None:
        now = time.monotonic()
        from alice.app import host

        # with ALICE's window open the chat in front is the one being read there: it isn't swapped under the user
        if self.last_open and now - self.last_open > IDLE_NEW and not (self.state.agent.busy or self.state._queued or host.window_open()):
            self.state.new_session()
        self.last_open = now
        pending = {k: v for k, v in {"text": text, "image": image, "autosend": autosend, "listen": listen}.items() if v}
        self.state.quick_pending = pending or None
        self.launcher(self.url)

    @property
    def live_url(self) -> str:
        port = self.server.httpd.server_address[1]
        return f"http://127.0.0.1:{port}/live?t={self.state.token}"

    def open_live(self) -> None:
        """ALICE Live (#1538): the bar that starts, shows and stops computer control. One bar: an open one gets the
        keyboard instead of a second one."""
        from alice.app import live

        if live.bar_open():
            live.come_here(self.state.bus.publish)
        else:
            self.live_launcher(self.live_url)

    def live_talk(self, on: bool) -> None:
        """The hold-to-talk key (#1554): down, the bar (opened if closed) listens; up, it stops and sends."""
        from alice.app import live

        live.talk(on, self.state.bus.publish, lambda: self.live_launcher(self.live_url + "&talk=1"))

    def ask_region(self) -> None:
        # the shortcut again while the picker is up would put a second one over it, with the dimmed screen as its picture
        if not _PICKING.acquire(blocking=False):
            return
        try:
            img = select_region()
        except Exception as e:  # if tkinter/mss is not available
            self.state.bus.publish({"type": "info", "level": "err", "text": _("could not select an area: {error}", error=e)})
            return
        finally:
            _PICKING.release()
        if img is not None:
            self.open(image=png_b64(img))

    def explain_clipboard(self) -> None:
        text = read_clipboard().strip()
        if text:
            self.open(text=_(EXPLAIN_CLIPBOARD, text=text[:6000]), autosend=True)
        else:
            self.open()

    @staticmethod
    def _launch(url: str) -> None:
        from alice.app import once
        from alice.app.window import _browser_candidates, hide_history

        url = once.address(url)
        w, h = 680, 440
        sw, sh = screen_size()
        x, y = (sw - w) // 2, max(40, sh // 5)
        for exe in _browser_candidates():
            profile = alice_home() / "quick-window"
            profile.mkdir(parents=True, exist_ok=True)
            hide_history()
            subprocess.Popen([exe, f"--app={url}", f"--window-size={w},{h}", f"--window-position={x},{y}",
                              f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        webbrowser.open(url)

    def start_hotkeys(self) -> bool:
        """Listen for global hotkeys. RegisterHotKey on Windows (no keyboard-slowing hook), pynput on others.
        False on failure."""
        def bg(fn):
            return lambda: threading.Thread(target=fn, daemon=True).start()

        mapping = {self.hotkeys.get("live", ""): bg(self.open_live)}
        if (getattr(getattr(self, "cfg", None), "data", None) or {}).get("quick", {}).get("enabled", True):
            mapping = {self.hotkeys["open"]: bg(self.open), self.hotkeys["region"]: bg(self.ask_region),
                       self.hotkeys["clipboard"]: bg(self.explain_clipboard), **mapping}
        from alice.hotkeys import IS_WIN, PynputHotkeys, WinHotkeys

        hk = WinHotkeys(mapping) if IS_WIN else PynputHotkeys(mapping)
        if hk.start():
            self._listener = hk
            taken = getattr(hk, "failed", None) or []
            if taken:  # the others work, and nobody said why these don't
                self.hotkey_problem = _("another program uses these shortcuts: {keys}. Pick others in Settings, Shortcuts.",
                                        keys=", ".join(taken))
            self._start_talk_key()
            return True
        self.hotkey_problem = getattr(hk, "problem", "") or _("the shortcuts are used by another program")
        return False

    def _start_talk_key(self) -> None:
        from alice.app import live

        key = live.talk_key(getattr(self, "cfg", None))
        if not key:
            return
        try:
            self._talk = live.TalkKey(key, self.live_talk)
            self._talk.start()
        except Exception as e:  # noqa: BLE001 - an unknown key or no pynput: the other shortcuts still work
            self._talk = None
            self.hotkey_problem = _("the hold-to-talk key {key} can't be used: {error}", key=key, error=e)

    def stop(self) -> None:
        if getattr(self, "_talk", None) is not None:
            self._talk.stop()
        if self._listener is not None:
            self._listener.stop()
        self.server.stop()
        try:
            if url_file().read_text(encoding="utf-8") == self.url:
                url_file().unlink()
        except OSError:
            pass  # already gone or not ours: the next start overwrites it


def url_file() -> Path:
    return alice_home() / "quick-url"


def open_running() -> bool:
    """Open the quick bar of an already running core/quick process (True), e.g. from a desktop shortcut."""
    import urllib.request

    try:
        url = url_file().read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not url.startswith("http://127.0.0.1:"):
        return False
    try:
        with urllib.request.urlopen(url, timeout=2) as r:  # noqa: S310 - our own local server
            if r.status != 200:
                return False
    except OSError:
        return False
    QuickBar._launch(url)
    return True


def quick_cmd(argv: list[str]) -> int:
    from rich.console import Console
    from rich.markup import escape

    from alice.config import load_config

    console = Console(highlight=False)
    if "--open" in argv and open_running():  # a desktop shortcut while the core/quick bar is already running
        return 0
    cfg = load_config()
    qb = QuickBar(cfg)
    if "--open" in argv:
        qb.open()
    ok = qb.start_hotkeys()
    if not ok:
        why = getattr(qb, "hotkey_problem", "") or _("the shortcuts could not be started")
        console.print("[yellow]" + _("Shortcuts are not working:") + f"[/] {escape(why)}. " + _("Quick bar address: {url}", url=qb.url))
    else:
        hk = qb.hotkeys
        console.print(("[bold magenta]" + _("ALICE quick bar") + "[/] " + _("ready: {open} open · {region} select an area · {clipboard} explain the clipboard.",
                        open=hk["open"], region=hk["region"], clipboard=hk["clipboard"]) + " [dim]" + _("Ctrl+C to quit") + "[/]"))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass  # Ctrl+C: shut down quietly
    finally:
        qb.stop()
    return 0
