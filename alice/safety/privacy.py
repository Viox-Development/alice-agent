"""Per-app privacy exclusions for screen capture (#1380).

Two lists in `[safety]`:

* `never_capture_apps`: these apps never reach a screen frame. Every mss grab in the process goes through
  `alice.tools.imaging.screen_capture()`, which masks (paints black) the on-screen area of every visible window of
  such an app before any caller sees the pixels; a computer-use task whose target or foreground window is such an app
  is refused before it starts (`check_target`), so not even its accessibility text is read.
* `private_target_only`: these apps are treated the same way, except when the task names them as its target (the
  window title or goal mentions the app): "fill in the form in KeePass" may look at KeePass, nothing else may.

An app matches when one of the names appears (case-insensitively) in the window title or the process name.

Windows are listed with EnumWindows on Windows, Quartz on macOS (when pyobjc is installed) and wmctrl on Linux (when
installed). Where no list can be read, only the window in front is known: a frame is blacked out completely when that
window is excluded, and `readiness` reports that background windows cannot be masked here.

Raw frames and audio are not kept on disk unless `[safety] debug_trace = true` (`retain_raw_media`).
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

log = logging.getLogger("alice.safety.privacy")

Rect = tuple[int, int, int, int]  # left, top, right, bottom in screen pixels


@dataclass(frozen=True)
class CapturePolicy:
    never: tuple[str, ...] = ()
    private: tuple[str, ...] = ()
    vaults: bool = False  # password managers are private too, without being listed

    @property
    def active(self) -> bool:
        return bool(self.never or self.private or self.vaults)

    @property
    def listed(self) -> bool:
        """Did the user name apps? Where a system doesn't tell which windows are open, only then is a step refused for it."""
        return bool(self.never or self.private)


# Password managers' own programs. Known by the program alone: a page about one, or a vault's web page, has its name in the title as well.
VAULTS = frozenset("1password bitwarden keepass keepassxc dashlane lastpass nordpass protonpass enpass roboform keeperpasswordmanager "
                   "passwords buttercup passwarden".split())


def vault(process: str) -> str:
    """The name of the password manager this program is, "" for any other."""
    name = re.sub(r"[^a-z0-9]", "", (process or "").lower().removesuffix(".exe"))
    return name if name in VAULTS else ""


@dataclass(frozen=True)
class WindowInfo:
    title: str
    process: str
    rect: Rect | None
    foreground: bool = False
    handle: int = field(default=0, compare=False)  # Windows: the HWND
    on_top: bool = field(default=False, compare=False)  # Windows: it stays before the others whichever is used


def _names(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(str(v).strip().lower() for v in value if str(v).strip()))


def _safety(cfg: Any) -> dict[str, Any]:
    data = getattr(cfg, "data", cfg)
    sec = (data or {}).get("safety") if isinstance(data, dict) else None
    return sec if isinstance(sec, dict) else {}


def policy_from(cfg: Any) -> CapturePolicy:
    sec = _safety(cfg)
    return CapturePolicy(_names(sec.get("never_capture_apps")), _names(sec.get("private_target_only")),
                         _truthy(sec.get("hide_password_managers", True)))


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "evet")
    return bool(value)


# The policy of this process: set by load_config() (configure), so capture code that has no config at hand (the mss
# wrapper, the HUD, the voice frames) still honours it.
_policy = CapturePolicy()
_debug_trace = False


def configure(cfg: Any) -> None:
    global _policy, _debug_trace
    _policy = policy_from(cfg)
    _debug_trace = _truthy(_safety(cfg).get("debug_trace", False))


def current_policy() -> CapturePolicy:
    return _policy


def retain_raw_media(cfg: Any = None) -> bool:
    """May raw screenshots or audio be written to disk? Only with `[safety] debug_trace = true`."""
    return _truthy(_safety(cfg).get("debug_trace", False)) if cfg is not None else _debug_trace


# ------------------------------------------------------------------ matching
def fold(text: str) -> str:
    """For comparing names: lower case, with the four i's of Turkish as one. "BANKACILIK" and "İş Bankası" never matched a
    name written in small letters."""
    return text.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()


def matching_app(names: Iterable[str], title: str, process: str) -> str:
    """The first excluded app name found in the window title or process name ("" = none)."""
    t, p = fold(title or ""), fold(process or "")
    for n in names:
        if n and (fold(n) in t or fold(n) in p):
            return n
    return ""


def _named_by(target: str, app: str) -> bool:
    return bool(target) and app in target.lower()


def excluded_app(win: WindowInfo, pol: CapturePolicy, target: str = "") -> str:
    """The app name that keeps this window out of a frame ("" = it may be captured)."""
    app = matching_app(pol.never, win.title, win.process)
    if app:
        return app
    app = matching_app(pol.private, win.title, win.process) or (vault(win.process) if pol.vaults else "")
    if app and not _named_by(target, app):
        return app
    return ""


# ------------------------------------------------------------------ window lists
def program(handle: int, names: dict[int, str]) -> str:
    """Windows: the program a window belongs to, "Discord.exe"; "" when Windows doesn't tell. `names`: the ones already asked for."""
    import ctypes
    import ctypes.wintypes as wintypes

    import psutil

    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(pid))  # type: ignore[attr-defined]
    if pid.value not in names:
        try:
            names[pid.value] = psutil.Process(pid.value).name()
        except psutil.Error:
            names[pid.value] = ""
    return names[pid.value]


def _windows_win32() -> list[WindowInfo] | None:
    import ctypes
    import ctypes.wintypes as wintypes

    u32 = ctypes.windll.user32  # type: ignore[attr-defined]
    fg = u32.GetForegroundWindow()
    out: list[WindowInfo] = []
    names: dict[int, str] = {}

    def each(h: int, _lparam: int) -> bool:
        if not u32.IsWindowVisible(h) or u32.IsIconic(h):
            return True
        r = wintypes.RECT()
        if not u32.GetWindowRect(h, ctypes.byref(r)) or r.right - r.left <= 0 or r.bottom - r.top <= 0:
            return True
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(h, buf, 256)
        out.append(WindowInfo(buf.value, program(h, names), (r.left, r.top, r.right, r.bottom),
                              h == fg or u32.GetAncestor(fg, 3) == h, int(h)))
        return True

    u32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    return out


def _windows_mac() -> list[WindowInfo] | None:
    try:
        import Quartz  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001 - pyobjc not installed: no list
        return None
    rows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    out: list[WindowInfo] = []
    first = True
    for w in rows:
        if int(w.get("kCGWindowLayer", 0) or 0) != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        x, y = int(b.get("X", 0)), int(b.get("Y", 0))
        rect = (x, y, x + int(b.get("Width", 0)), y + int(b.get("Height", 0)))
        out.append(WindowInfo(str(w.get("kCGWindowName") or ""), str(w.get("kCGWindowOwnerName") or ""), rect, first))
        first = False  # the list is front to back
    return out


def _windows_linux(run: Callable[..., Any] = subprocess.run) -> list[WindowInfo] | None:
    exe = shutil.which("wmctrl")
    if not exe:
        return None
    try:
        r = run([exe, "-lpG"], capture_output=True, text=True, timeout=0.5)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    import psutil

    out: list[WindowInfo] = []
    for line in (r.stdout or "").splitlines():
        f = line.split(None, 8)
        if len(f) < 8:
            continue
        try:
            pid, x, y, w, h = (int(v) for v in f[2:7])
        except ValueError:
            continue
        try:
            proc = psutil.Process(pid).name() if pid > 0 else ""
        except psutil.Error:
            proc = ""
        out.append(WindowInfo(f[8] if len(f) > 8 else "", proc, (x, y, x + w, y + h)))
    return out


_cache: dict[str, Any] = {"at": -1e9, "wins": None}
_cache_lock = threading.Lock()
CACHE_SECONDS = 0.25  # voice frames and the HUD grab often; windows rarely move faster than this


def visible_windows(fresh: bool = False) -> list[WindowInfo] | None:
    """Visible top-level windows with their screen rects, or None when this system's list cannot be read."""
    now = time.monotonic()
    with _cache_lock:
        if not fresh and now - _cache["at"] < CACHE_SECONDS:
            return _cache["wins"]
    try:
        if sys.platform == "win32":
            wins = _windows_win32()
        elif sys.platform == "darwin":
            wins = _windows_mac()
        elif sys.platform.startswith("linux"):
            wins = _windows_linux()
        else:
            wins = None
    except Exception as e:  # noqa: BLE001 - a failed list is "unknown", never "nothing excluded is open"
        log.warning("could not list windows: %s", e)
        wins = None
    with _cache_lock:
        _cache.update(at=now, wins=wins)
    return wins


def foreground_window() -> WindowInfo | None:
    from alice.core.monitors import foreground_process
    from alice.reflex.observers import foreground_title

    try:
        title, proc = foreground_title(), foreground_process() or ""
    except Exception:  # noqa: BLE001
        return None
    if not title and not proc:
        return None
    return WindowInfo(title, proc, None, True)


def can_list_windows() -> bool:
    return visible_windows() is not None


# ------------------------------------------------------------------ masking
def masked_areas(pol: CapturePolicy, region: Rect, windows: list[WindowInfo] | None,
                 foreground: WindowInfo | None = None, target: str = "") -> list[Rect]:
    """Rects (relative to `region`) to paint black. With no window list, the whole region when the window in front
    is excluded."""
    left, top, right, bottom = region
    if windows is None:
        if foreground is not None and excluded_app(foreground, pol, target):
            return [(0, 0, right - left, bottom - top)]
        return []
    out: list[Rect] = []
    for w in windows:
        if not excluded_app(w, pol, target):
            continue
        if w.rect is None:
            return [(0, 0, right - left, bottom - top)]  # excluded and position unknown: the whole frame
        l, t, r, b = max(w.rect[0], left), max(w.rect[1], top), min(w.rect[2], right), min(w.rect[3], bottom)
        if l < r and t < b:
            out.append((l - left, t - top, r - left, b - top))
    return out


def mask_bgra(raw: bytearray, width: int, areas: list[Rect]) -> None:
    """Paint the areas black in a BGRA buffer (mss ScreenShot.raw), in place."""
    for l, t, r, b in areas:
        row = bytes((r - l) * 4)
        for y in range(t, b):
            off = (y * width + l) * 4
            raw[off:off + len(row)] = row


def guard_shot(shot: Any, target: str = "", pol: CapturePolicy | None = None,
               windows: list[WindowInfo] | None | bool = False) -> Any:
    """Mask the excluded windows in an mss ScreenShot before anyone reads it. windows=False: list them now."""
    pol = pol or _policy
    if not pol.active:
        return shot
    wins = visible_windows() if windows is False else windows
    fg = foreground_window() if wins is None else None
    if not any(excluded_app(w, pol, target) for w in (wins if isinstance(wins, list) else [fg] if fg is not None else [])):
        return shot
    left, top = int(shot.pos.left), int(shot.pos.top)
    w, h = int(shot.size.width), int(shot.size.height)
    areas = masked_areas(pol, (left, top, left + w, top + h), wins if isinstance(wins, list) else None, fg, target)
    if areas:
        mask_bgra(shot.raw, w, areas)
    return shot


class GuardedCapture:
    """An mss object whose grab() masks excluded apps. Everything else is the real mss object."""

    def __init__(self, inner: Any):
        self._inner = inner

    def __enter__(self) -> "GuardedCapture":
        self._inner.__enter__()
        return self

    def __exit__(self, *exc: Any) -> Any:
        return self._inner.__exit__(*exc)

    def grab(self, monitor: Any) -> Any:
        return guard_shot(self._inner.grab(monitor))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


# ------------------------------------------------------------------ task gate
def check_target(cfg: Any, title: str = "", goal: str = "", foreground: WindowInfo | None | bool = False) -> str:
    """Why a computer-use task on this target must not start ("" = it may). Called before the first frame or
    accessibility read: the target window (or the one in front when no title is given) must not be excluded."""
    pol = policy_from(cfg) if cfg is not None else _policy
    if not pol.active:
        return ""
    target = f"{title} {goal}".strip()
    if title.strip():
        app = matching_app(pol.never, title, "")
        if app:
            return (f"the target window '{title}' is '{app}', which is in [safety] never_capture_apps: ALICE never "
                    "looks at it. Ask the user to do this step themselves.")
    fg = foreground_window() if foreground is False else foreground
    if not title.strip():
        if fg is None and not pol.listed:
            return ""
        if fg is None:
            return ("cannot tell which window is in front, and [safety] never_capture_apps / private_target_only are "
                    "set: give the target window's title")
        app = excluded_app(fg, pol, target)
        if app:
            return (f"the window in front ('{fg.title or fg.process}') is '{app}', excluded by [safety] "
                    "never_capture_apps / private_target_only / hide_password_managers: ALICE does not look at it. Bring the target window to "
                    "the front and give its title, or ask the user to do this step themselves.")
    return ""


# ------------------------------------------------------------------ first-frame notice
_announced: set[str] = set()
_announce_lock = threading.Lock()


def announce_frames(provider: str, emit: Callable[[str], None] | None = None) -> bool:
    """Once per provider in this process, before its first screen frame: tell the user which provider receives
    screen frames (HUD card, chat line, log). True when the notice was shown now."""
    provider = (provider or "").strip()
    if not provider:
        return False
    with _announce_lock:
        if provider in _announced:
            return False
        _announced.add(provider)
    from alice.i18n import _

    text = _("Screen frames are being sent to {provider} for this task. Apps in never_capture_apps are blacked out.",
             provider=provider)
    log.info("first screen frame to %s", provider)
    try:
        from alice.hud import client

        client.show("card", ttl=8.0, title=_("Screen sharing"), text=text, id="frame-consent")
    except Exception:  # noqa: BLE001 - no HUD: the chat line and the log still say it
        pass
    if emit is not None:
        try:
            emit(text)
        except Exception:  # noqa: BLE001
            pass
    return True
