"""ALICE's identity on Windows: its AppUserModelID, toasts sent under it, and the shortcut that carries it (#1198).

Windows names a toast's sender, and groups taskbar buttons, by the AppUserModelID (AUMID). ALICE used to send toasts
with PowerShell's AUMID, so they said "Windows PowerShell". Now:

* `register()` writes HKCU\\Software\\Classes\\AppUserModelId\\Viox.ALICE (DisplayName "ALICE" and the icon). That is
  enough for an unpackaged app's toasts to show ALICE's name and icon, with or without a shortcut; idempotent.
* `stamp_shortcut()` puts the same AUMID on ALICE's Start menu/desktop shortcut (System.AppUserModel.ID), so the
  window, the pinned shortcut and the toasts are one app for the shell.
* `set_process_id()` gives the running process that AUMID (its windows group with the shortcut).
* `toast()` shows a toast through the WinRT API in this process (no PowerShell); clicking it calls `on_click`.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape

AUMID = "Viox.ALICE"
STAMPED = AUMID + " taskbar"  # what `_stamp_existing` has done
DISPLAY_NAME = "ALICE"
REG_KEY = "Software\\Classes\\AppUserModelId\\" + AUMID

STATIC = Path(__file__).resolve().parent / "app" / "static"


def icon_png() -> Path:
    return STATIC / "alice.png"


def icon_ico() -> Path:
    return STATIC / "alice.ico"


def register(icon: Path | None = None) -> bool:
    """Register ALICE's AUMID for the current user (name + icon the toasts show). Writes only what differs, so it is
    cheap to call on every start. False off Windows or if the registry can't be written."""
    if sys.platform != "win32":
        return False
    import winreg

    want = {"DisplayName": DISPLAY_NAME, "IconUri": str(icon or icon_png()), "IconBackgroundColor": "0"}
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG_KEY, 0,
                                winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            for name, value in want.items():
                try:
                    if winreg.QueryValueEx(k, name)[0] == value:
                        continue
                except OSError:
                    pass  # not set yet
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        return True
    except OSError:
        return False


def set_process_id(aumid: str = AUMID) -> bool:
    """SetCurrentProcessExplicitAppUserModelID: this process's windows belong to ALICE (not to python.exe)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(aumid)) == 0  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False


# The shell's property store is a COM interface; C# reaches it in a few lines where ctypes would need a vtable by hand.
# It runs once, when a shortcut is made, and the PowerShell exits right after (nothing long-lived).
_STAMP_CS = r"""
using System; using System.Runtime.InteropServices;
public static class AliceLnk {
  [StructLayout(LayoutKind.Sequential, Pack=4)] public struct PK { public Guid f; public uint p; }
  [StructLayout(LayoutKind.Explicit)] public struct PV { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr s; }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPS { int GetCount(out uint c); int GetAt(uint i, out PK k); int GetValue(ref PK k, out PV v);
                  int SetValue(ref PK k, ref PV v); int Commit(); }
  [DllImport("shell32.dll", CharSet=CharSet.Unicode, PreserveSig=false)]
  static extern void SHGetPropertyStoreFromParsingName(string path, IntPtr bc, int flags, ref Guid iid,
      [MarshalAs(UnmanagedType.Interface)] out IPS ps);
  public static void Stamp(string path, string id) {
    Guid iid = new Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"); IPS ps;
    SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 2, ref iid, out ps);
    PK k = new PK(); k.f = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"); k.p = 5;
    PV v = new PV(); v.vt = 31; v.s = Marshal.StringToCoTaskMemUni(id);
    try { Marshal.ThrowExceptionForHR(ps.SetValue(ref k, ref v)); Marshal.ThrowExceptionForHR(ps.Commit()); }
    finally { Marshal.FreeCoTaskMem(v.s); Marshal.ReleaseComObject(ps); }
  }
}
"""


def _ps(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def stamp_shortcut(paths: list[Path], aumid: str = AUMID) -> bool:
    """Write System.AppUserModel.ID on the given .lnk files. False if it failed (the shortcut still works without)."""
    paths = [p for p in paths if str(p).lower().endswith(".lnk")]
    if sys.platform != "win32" or not paths:
        return False
    script = ("Add-Type -TypeDefinition " + _ps(_STAMP_CS) + ";"
              + "".join(f"[AliceLnk]::Stamp({_ps(str(p))},{_ps(aumid)});" for p in paths))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                           timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def shortcut_paths() -> list[Path]:
    """ALICE.lnk on the Start menu and the desktop (where `alice shortcut` / the installer put them), and the copy Windows
    makes when the user pins ALICE to the taskbar, if they exist. A pinned one from before the AUMID started ALICE beside
    itself: its window got a button of its own."""
    roaming = _shell_folder(0x1A)
    pinned = roaming / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar" if roaming else None
    return [p / "ALICE.lnk" for p in (_shell_folder(0x02), _shell_folder(0x10), pinned) if p and (p / "ALICE.lnk").is_file()]


def refresh_shortcuts(paths: list[Path]) -> None:
    """Tell the shell that these files changed: the taskbar keeps what it read of a pinned shortcut."""
    try:
        import ctypes

        for p in paths:  # SHCNE_UPDATEITEM, SHCNF_PATHW
            ctypes.windll.shell32.SHChangeNotify(0x2000, 0x0005, ctypes.c_wchar_p(str(p)), None)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass  # not Windows; else it is read again at the next sign-in


def _shell_folder(csidl: int) -> Path | None:
    """A shell folder of this user (0x02 Start menu Programs, 0x10 Desktop, 0x1A roaming AppData, also when moved to OneDrive)."""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:  # type: ignore[attr-defined]
            return Path(buf.value)
    except (AttributeError, OSError):
        pass  # not Windows
    return None


def _stamp_existing() -> None:
    """Once per install: shortcuts made before #1198 get the AUMID (a marker file records that it was done). STAMPED changes when
    more shortcuts count."""
    from alice.config import alice_home

    marker = alice_home() / ".aumid-shortcut"
    try:
        if marker.read_text(encoding="utf-8").strip() == STAMPED:
            return
    except OSError:
        pass  # not done yet
    links = shortcut_paths()
    if links and not stamp_shortcut(links):
        return  # try again next start
    refresh_shortcuts(links)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(STAMPED, encoding="utf-8")
    except OSError:
        pass  # done again next start; harmless


def claim() -> None:
    """At the start of the app or the core: this process is ALICE (AUMID), the AUMID is registered with its name and
    icon, existing shortcuts carry it, and the named launchers exist and match this Python (in the background)."""
    if sys.platform != "win32":
        return
    set_process_id()
    register()
    threading.Thread(target=_background_setup, name="alice-aumid", daemon=True).start()


def _background_setup() -> None:
    _stamp_existing()
    from alice import winlauncher

    if winlauncher.ensure() and not winlauncher.shortcuts_current():
        winlauncher.retarget_shortcuts()


def toast_xml(title: str, body: str = "", launch: str = "open") -> str:
    lines = f"<text>{escape(title)}</text>" + (f"<text>{escape(body)}</text>" if body else "")
    return (f'<toast launch="{escape(launch, {chr(34): "&quot;"})}"><visual><binding template="ToastGeneric">'
            f"{lines}</binding></visual></toast>")


# Toasts whose click is still awaited: WinRT drops the handler when the Python object goes, so keep a few around.
_live: list[Any] = []
_lock = threading.Lock()
_KEEP = 20


def toast(title: str, body: str = "", on_click: Callable[[], None] | None = None) -> bool:
    """Show a toast as ALICE through WinRT. False if WinRT isn't available or Windows refused it (caller falls back)."""
    if sys.platform != "win32":
        return False
    try:
        from winrt.windows.data.xml.dom import XmlDocument
        from winrt.windows.ui.notifications import ToastNotification, ToastNotificationManager
    except ImportError:
        return False
    try:
        register()
        doc = XmlDocument()
        doc.load_xml(toast_xml(title, body))
        note = ToastNotification(doc)
        if on_click is not None:
            def clicked(_sender: Any, _args: Any) -> None:
                try:
                    on_click()
                except Exception:  # noqa: BLE001 - a failed click handler must not reach WinRT's thread
                    pass
            note.add_activated(clicked)
        ToastNotificationManager.create_toast_notifier_with_id(AUMID).show(note)
        with _lock:
            _live.append(note)
            del _live[:-_KEEP]
        return True
    except Exception:  # noqa: BLE001 - WinRT raises OSError subclasses and RuntimeError; any of them means fall back
        return False


def focus_window(title: str, owner: Callable[[int], bool] | None = None) -> bool:
    """Restore and bring forward the visible top-level window whose title is exactly `title` (and whose process
    `owner(pid)` accepts, when given). False if there is none.
    (A toast click hands its app the right to take the foreground, so SetForegroundWindow works here.)"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import ctypes.wintypes

        wintypes = ctypes.wintypes
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(64)
                user32.GetWindowTextW(hwnd, buf, 64)
                if buf.value == title:
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if owner is None or owner(int(pid.value)):
                        found.append(hwnd)
                        return False
            return True

        user32.EnumWindows(each, 0)
        if not found:
            return False
        if user32.IsIconic(found[0]):
            user32.ShowWindow(found[0], 9)  # SW_RESTORE, only when minimized (a maximized window stays maximized)
        user32.SetForegroundWindow(found[0])
        return True
    except (AttributeError, OSError):
        return False


def open_alice() -> None:
    """Toast click: bring ALICE's window to the front, or open it if none is open (as the core's child, #1198)."""
    from alice.app import host

    if host.OWNER is not None and host.OWNER.open():
        return
    if focus_window("ALICE"):
        return
    from alice import runtime, winlauncher

    subprocess.Popen([str(winlauncher.exe("app", runtime.python())), "-m", "alice", "app"], cwd=str(Path.home()),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
