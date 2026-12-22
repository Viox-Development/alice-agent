"""Computer-use readiness: is this machine ready for ALICE to see the screen and act on it? (#1380)

A missing permission used to surface in the middle of a task as an empty screenshot, a click that went nowhere or a
COM error. `check_computer_use_readiness` asks the system up front, in well under 200 ms, and says what to turn on
and where:

* Windows: UI Automation available; ALICE and the window in front run at the same elevation (Windows blocks input
  from a normal program into an "as administrator" window); microphone access for desktop apps.
* macOS: Screen Recording, Accessibility and Microphone permissions.
* Linux: an X11 or Wayland desktop session, AT-SPI (the accessibility bus) and, on Wayland, the GlobalShortcuts
  portal.
* Everywhere: the double-Esc kill switch (#1378), whether the chat model can see screenshots (#1211), the HUD, and
  whether the per-app privacy exclusions can be enforced on this system.

`alice doctor --computer-use` prints it, Settings > Health shows it as one row, and `preflight()` runs before a
screen task starts (Reflex on the desktop, computer_task) and refuses it with the fix message when a permission the
task cannot work without is missing.

Every system query is a module-level function, so tests replace them; none waits on the network.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from alice.i18n import _

OK, MISSING, WARN, SKIP = "ok", "missing", "warn", "skip"

# Checks a screen task cannot work without: preflight() refuses to start when one of them is MISSING.
BLOCKING = frozenset({"screen_recording", "accessibility", "elevation", "display"})


@dataclass
class ReadinessCheck:
    name: str  # stable id: screen_recording, accessibility, microphone, elevation, uia, display, at_spi, ...
    label: str  # for people
    status: str  # ok | missing | warn | skip
    detail: str
    fix: str = ""  # what to do; for a missing permission, the exact place in the OS settings


@dataclass
class ReadinessReport:
    platform: str
    checks: list[ReadinessCheck] = field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return not any(c.status == MISSING for c in self.checks)

    @property
    def missing(self) -> list[ReadinessCheck]:
        return [c for c in self.checks if c.status == MISSING]

    @property
    def blocking(self) -> list[ReadinessCheck]:
        return [c for c in self.checks if c.status == MISSING and c.name in BLOCKING]

    def get(self, name: str) -> ReadinessCheck | None:
        return next((c for c in self.checks if c.name == name), None)

    def to_dict(self) -> dict[str, Any]:
        return {"platform": self.platform, "ok": self.ok, "elapsed_ms": round(self.elapsed_ms, 1),
                "checks": [asdict(c) for c in self.checks]}

    def fix_message(self) -> str:
        """One message for a refused task: every blocking problem with its fix (model-facing, English)."""
        return "; ".join(f"{c.name}: {c.detail}" + (f" (fix: {c.fix})" if c.fix else "") for c in self.blocking)


# ------------------------------------------------------------------ system queries (replaced in tests)
def _mac_screen_recording() -> bool | None:
    """CGPreflightScreenCaptureAccess: True/False, None when it cannot be asked."""
    import ctypes
    import ctypes.util

    path = ctypes.util.find_library("CoreGraphics")
    if not path:
        return None
    cg = ctypes.cdll.LoadLibrary(path)
    fn = getattr(cg, "CGPreflightScreenCaptureAccess", None)
    if fn is None:
        return None
    fn.restype = ctypes.c_bool
    return bool(fn())


def _mac_accessibility() -> bool | None:
    import ctypes
    import ctypes.util

    path = ctypes.util.find_library("ApplicationServices")
    if not path:
        return None
    lib = ctypes.cdll.LoadLibrary(path)
    lib.AXIsProcessTrusted.restype = ctypes.c_bool
    return bool(lib.AXIsProcessTrusted())


def _mac_microphone() -> bool | None:
    """AVCaptureDevice authorization: True authorized, False denied/restricted, None unknown or not asked yet."""
    try:
        import AVFoundation  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001 - pyobjc not installed
        return None
    status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio)
    return {3: True, 1: False, 2: False}.get(int(status))


def _win_is_admin() -> bool:
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def _behind_the_bar() -> int:
    """The handle of the window the user means while ALICE Live's bar has the focus, as it does when they have just spoken
    or typed there; 0 when the bar is not in front."""
    from alice.reflex import instant, observers

    if not observers._bar_in_front():
        return 0
    window = instant.front_window()
    return int(getattr(window, "handle", 0) or 0)


def _win_foreground_elevated() -> tuple[str, bool | None]:
    """(title, elevated) of the window in front, or of the one behind ALICE's own bar. elevated None: could not tell. A
    process ALICE may not even query (access denied) runs at a higher integrity level, i.e. as administrator."""
    import ctypes
    import ctypes.wintypes as wintypes

    u32, k32, adv = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.advapi32  # type: ignore[attr-defined]
    hwnd = _behind_the_bar() or u32.GetForegroundWindow()
    if not hwnd:
        return "", None
    buf = ctypes.create_unicode_buffer(256)
    u32.GetWindowTextW(hwnd, buf, 256)
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not proc:
        return buf.value, True if k32.GetLastError() == 5 else None  # ERROR_ACCESS_DENIED
    try:
        token = wintypes.HANDLE()
        if not adv.OpenProcessToken(proc, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            return buf.value, True if k32.GetLastError() == 5 else None
        try:
            elevated, size = wintypes.DWORD(), wintypes.DWORD()
            if not adv.GetTokenInformation(token, 20, ctypes.byref(elevated), 4, ctypes.byref(size)):  # TokenElevation
                return buf.value, None
            return buf.value, bool(elevated.value)
        finally:
            k32.CloseHandle(token)
    finally:
        k32.CloseHandle(proc)


def _win_microphone_denied() -> bool | None:
    """Settings > Privacy & security > Microphone: True when desktop apps are denied the microphone."""
    import winreg  # type: ignore[import-not-found]

    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    try:
        for sub in (base, base + r"\NonPackaged"):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as k:
                value, _kind = winreg.QueryValueEx(k, "Value")
                if str(value).lower() == "deny":
                    return True
    except OSError:
        return None
    return False


def _module_available(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _linux_session() -> str:
    """"x11", "wayland" or "" (no desktop session)."""
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return ""


def _linux_at_spi() -> bool:
    if os.environ.get("AT_SPI_BUS_ADDRESS"):
        return True
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Atspi", "2.0")
        return True
    except Exception:  # noqa: BLE001 - no PyGObject or no Atspi typelib
        return _module_available("pyatspi")


def _linux_global_shortcuts_portal(timeout: float = 0.15) -> bool | None:
    exe = shutil.which("gdbus")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "introspect", "--session", "--dest", "org.freedesktop.portal.Desktop",
                            "--object-path", "/org/freedesktop/portal/desktop"],
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return "org.freedesktop.portal.GlobalShortcuts" in (r.stdout or "")


def _hud_listening(port: int) -> bool:
    """Is something bound to the HUD's UDP port? Binding it ourselves succeeds only when nothing is."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", int(port)))
        return False
    except OSError:
        return True
    finally:
        s.close()


# ------------------------------------------------------------------ checks
def _windows_checks(cfg: Any, voice: bool) -> list[ReadinessCheck]:
    out: list[ReadinessCheck] = []
    if _module_available("pywinauto"):
        out.append(ReadinessCheck("uia", _("UI Automation"), OK, _("pywinauto is installed")))
    else:
        out.append(ReadinessCheck("uia", _("UI Automation"), MISSING, _("pywinauto is not installed"),
                                  'pip install "alice-harness[computer]"'))
    admin = _win_is_admin()
    title, elevated = _win_foreground_elevated()
    if elevated and not admin:
        out.append(ReadinessCheck(
            "elevation", _("Administrator windows"), MISSING,
            _("the window in front ({title}) runs as administrator and ALICE does not: Windows blocks ALICE's clicks "
              "and typing in it", title=title or "?"),
            _("start ALICE as administrator, or restart that app without administrator rights")))
    else:
        out.append(ReadinessCheck("elevation", _("Administrator windows"), OK,
                                  _("ALICE runs as administrator") if admin
                                  else _("the window in front runs at the same level as ALICE")))
    if voice:
        denied = _win_microphone_denied()
        if denied:
            out.append(ReadinessCheck("microphone", _("Microphone"), MISSING, _("desktop apps may not use the microphone"),
                                      _("Settings > Privacy & security > Microphone > Let desktop apps access your "
                                        "microphone")))
        else:
            out.append(ReadinessCheck("microphone", _("Microphone"), OK if denied is False else SKIP,
                                      _("allowed") if denied is False else _("could not be checked")))
    return out


def _mac_checks(cfg: Any, voice: bool) -> list[ReadinessCheck]:
    out: list[ReadinessCheck] = []
    rows = (("screen_recording", _("Screen Recording"), _mac_screen_recording,
             _("System Settings > Privacy & Security > Screen & System Audio Recording: turn on the app ALICE runs in "
               "(Terminal or ALICE), then restart it")),
            ("accessibility", _("Accessibility"), _mac_accessibility,
             _("System Settings > Privacy & Security > Accessibility: turn on the app ALICE runs in (Terminal or "
               "ALICE)")))
    if voice:
        rows += (("microphone", _("Microphone"), _mac_microphone,
                  _("System Settings > Privacy & Security > Microphone: turn on the app ALICE runs in")),)
    for name, label, probe, fix in rows:
        try:
            granted = probe()
        except Exception:  # noqa: BLE001 - the framework could not be asked
            granted = None
        if granted is True:
            out.append(ReadinessCheck(name, label, OK, _("allowed")))
        elif granted is False:
            out.append(ReadinessCheck(name, label, MISSING, _("not allowed"), fix))
        else:
            out.append(ReadinessCheck(name, label, SKIP, _("could not be checked"), fix))
    return out


def _linux_checks(cfg: Any, voice: bool) -> list[ReadinessCheck]:
    out: list[ReadinessCheck] = []
    session = _linux_session()
    if not session:
        out.append(ReadinessCheck("display", _("Desktop session"), MISSING,
                                  _("no X11 or Wayland session (DISPLAY and WAYLAND_DISPLAY are empty)"),
                                  _("run ALICE inside a desktop session")))
        return out
    if session == "wayland":
        out.append(ReadinessCheck(
            "display", _("Desktop session"), WARN,
            _("Wayland: other programs' windows cannot be captured or controlled directly"),
            _("log in with an X11 session (e.g. 'Ubuntu on Xorg' on the login screen) for full screen control")))
        portal = _linux_global_shortcuts_portal()
        out.append(ReadinessCheck(
            "global_shortcuts", _("Global shortcuts portal"), OK if portal else WARN,
            _("available") if portal else _("the GlobalShortcuts portal is not available"),
            "" if portal else _("bind the shortcut to `alice quick --open` in your desktop's keyboard settings")))
    else:
        out.append(ReadinessCheck("display", _("Desktop session"), OK, _("X11")))
    if _linux_at_spi():
        out.append(ReadinessCheck("at_spi", _("Accessibility bus (AT-SPI)"), OK, _("available")))
    else:
        out.append(ReadinessCheck(
            "at_spi", _("Accessibility bus (AT-SPI)"), WARN, _("AT-SPI is not available: only on-screen text (OCR) is read"),
            _("install python3-gi and gir1.2-atspi-2.0, then: gsettings set org.gnome.desktop.interface "
              "toolkit-accessibility true")))
    return out


def _kill_switch_check(cfg: Any) -> ReadinessCheck:
    from alice.safety.killswitch import global_kill_switch, live_blocked_reason

    label = _("Kill switch (double Esc)")
    reason = live_blocked_reason(cfg)
    if reason:
        fix = (_("set [safety] kill_switch = true") if "disabled" in reason
               else _("on Linux and macOS it needs pynput and the Accessibility/input permission"))
        return ReadinessCheck("kill_switch", label, MISSING, reason, fix)
    if global_kill_switch.active:
        return ReadinessCheck("kill_switch", label, OK, _("listening"))
    return ReadinessCheck("kill_switch", label, SKIP, _("not started in this process (the core starts it)"))


def _vision_check(cfg: Any, router: Any) -> ReadinessCheck:
    label = _("Model sees screenshots")
    if router is None:
        return ReadinessCheck("vision", label, SKIP, _("no model router here"))
    try:
        ref = router.model_for("brain")
        sees = bool(ref) and router.supports_vision(ref)
    except Exception as e:  # noqa: BLE001 - a broken provider config is reported, not raised
        return ReadinessCheck("vision", label, WARN, str(e)[:160])
    if not ref:
        return ReadinessCheck("vision", label, WARN, _("no chat model is ready"),
                              _("add a provider key (Connections → Model keys and accounts)"))
    if sees:
        return ReadinessCheck("vision", label, OK, _("{model} sees images", model=ref))
    return ReadinessCheck("vision", label, WARN,
                          _("{model} does not see images: screenshots are turned into text descriptions first",
                            model=ref),
                          _("pick a model that sees images, or add it to vision_models of its provider"))


def _hud_check(cfg: Any) -> ReadinessCheck:
    label = _("HUD")
    hud = (getattr(cfg, "data", {}) or {}).get("hud") or {}
    if not hud.get("enabled"):
        return ReadinessCheck("hud", label, SKIP, _("off: no on-screen previews of clicks"),
                              _("turn it on with [hud] enabled = true"))
    if _hud_listening(int(hud.get("port", 41240))):
        return ReadinessCheck("hud", label, OK, _("running"))
    return ReadinessCheck("hud", label, WARN, _("turned on but not running"),
                          _("the core starts it: alice core run"))


def _privacy_check(cfg: Any) -> ReadinessCheck:
    from alice.safety import privacy

    label = _("App privacy exclusions")
    pol = privacy.policy_from(cfg)
    if not pol.active:
        return ReadinessCheck("privacy", label, SKIP, _("no excluded apps"),
                              _("list apps ALICE must never see in [safety] never_capture_apps"))
    names = ", ".join(pol.never + pol.private)
    if privacy.can_list_windows():
        return ReadinessCheck("privacy", label, OK, _("blacked out of every screenshot: {apps}", apps=names))
    return ReadinessCheck("privacy", label, WARN,
                          _("only the window in front can be checked here: a screenshot is blacked out completely "
                            "when it is excluded, background windows are not masked ({apps})", apps=names),
                          _("install wmctrl (Linux) or pyobjc (macOS) so excluded windows can be masked"))


def _voice_on(cfg: Any) -> bool:
    return bool(((getattr(cfg, "data", {}) or {}).get("voice") or {}).get("enabled"))


def check_computer_use_readiness(cfg: Any, router: Any = None, platform: str | None = None,
                                 voice: bool | None = None) -> ReadinessReport:
    """Every readiness check for this machine. platform: sys.platform (tests pass their own)."""
    plat = platform or sys.platform
    voice = _voice_on(cfg) if voice is None else voice
    t0 = time.perf_counter()
    report = ReadinessReport(plat)
    groups: list[Callable[[], list[ReadinessCheck]]] = []
    if plat == "win32":
        groups.append(lambda: _windows_checks(cfg, voice))
    elif plat == "darwin":
        groups.append(lambda: _mac_checks(cfg, voice))
    elif plat.startswith("linux"):
        groups.append(lambda: _linux_checks(cfg, voice))
    groups += [lambda: [_kill_switch_check(cfg)], lambda: [_vision_check(cfg, router)], lambda: [_hud_check(cfg)],
               lambda: [_privacy_check(cfg)]]
    for g in groups:
        try:
            report.checks.extend(g())
        except Exception as e:  # noqa: BLE001 - one broken probe must not hide the others
            report.checks.append(ReadinessCheck("error", _("Check failed"), WARN, f"{type(e).__name__}: {e}"[:160]))
    report.elapsed_ms = (time.perf_counter() - t0) * 1000
    return report


# ------------------------------------------------------------------ before a task
ENABLED = True  # tests turn the real preflight off (conftest); its own tests turn it back on
CACHE_SECONDS = 30.0
_cache: dict[str, Any] = {"at": -1e9, "report": None}
_cache_lock = threading.Lock()


def preflight(cfg: Any, router: Any = None, title: str = "", goal: str = "") -> str:
    """Why this screen task must not start ("" = go): a missing permission it cannot work without, or a target the
    privacy exclusions keep ALICE away from. The permission part is cached for CACHE_SECONDS (a task's steps do not
    re-ask the system); an elevation mismatch is never cached, it depends on the window in front."""
    if not ENABLED:
        return ""
    from alice.safety import privacy

    blocked = privacy.check_target(cfg, title=title, goal=goal)
    if blocked:
        return blocked
    now = time.monotonic()
    with _cache_lock:
        report = _cache["report"] if now - _cache["at"] < CACHE_SECONDS and sys.platform != "win32" else None
    if report is None:  # on Windows always fresh: the elevation check follows the window in front
        report = check_computer_use_readiness(cfg, router, voice=False)
        with _cache_lock:
            _cache.update(at=now, report=report)
    if report.blocking:
        return "this machine is not ready for screen work: " + report.fix_message()
    return ""


def clear_cache() -> None:
    with _cache_lock:
        _cache.update(at=-1e9, report=None)
