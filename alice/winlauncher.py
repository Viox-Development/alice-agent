"""Named ALICE processes on Windows (#1198): alice-app.exe, alice-core.exe, alice-helper.exe instead of pythonw.exe.

Task Manager names a process by its exe's FileDescription and shows its icon, so every ALICE process used to be a
row called "Python". Renaming a venv's Scripts\\pythonw.exe doesn't help: that file is only a redirector that starts
the base interpreter as a child, and the child is what Task Manager shows.

So each launcher here is a copy of the *base* pythonw.exe with its version resource (FileDescription "ALICE",
"ALICE core", "ALICE helper") and icon replaced. A copy is a full interpreter, so it must find what pythonw.exe finds:

* venv (installer, install.ps1): the copies go in the venv's Scripts folder with the base python3XX.dll next to them.
  Python finds pyvenv.cfg in the parent folder, so sys.prefix is the venv and its packages load, as with pythonw.
* no venv (ALICE on a system Python): the copies go next to pythonw.exe in the Python folder itself, where the DLL is.
  If that folder isn't writable there are no launchers and ALICE runs as pythonw.exe, as before.

`ensure()` makes them (idempotent, cheap when nothing changed) and remakes them when the Python changes (its
pythonw.exe or DLL differs from the recorded stamp). Each new launcher is test-run once before it is used; one that
doesn't start is deleted, so a broken copy can never stop ALICE from starting.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

# Never name one like a console command in [project.scripts]: file names ignore case on Windows, so the app launcher,
# once called ALICE.exe, replaced pip's alice.exe in the same folder. `alice` in a terminal then started a bare Python
# without a console, and the next `pip install -e .` in turn replaced the launcher that the shortcuts open.
ROLES = {"app": ("alice-app.exe", "ALICE"), "core": ("alice-core.exe", "ALICE core"),
         "helper": ("alice-helper.exe", "ALICE helper")}
OLD_APP = "alice.exe"  # the app launcher's name until 0.9.0; shortcuts of those installs still point at it
STAMP = "alice-launchers.json"
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
LANG_EN_US = 0x0409


# ------------------------------------------------------------------ where
def base_dir() -> Path:
    """The folder of the real interpreter (pythonw.exe and python3XX.dll), also from inside a venv."""
    return Path(sys.base_prefix)


def _in_venv() -> bool:
    return sys.prefix != sys.base_prefix


def target_dir() -> Path:
    """Where the launchers live: the venv's Scripts folder, or the Python folder itself."""
    return Path(sys.prefix) / "Scripts" if _in_venv() else Path(sys.base_prefix)


def _dlls(base: Path) -> list[Path]:
    """The DLLs a copied interpreter loads from its own folder (python3XX.dll, python3.dll, the VC runtime)."""
    major, minor = sys.version_info[:2]
    names = [f"python{major}{minor}.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"]
    return [base / n for n in names if (base / n).is_file()]


def path(role: str) -> Path | None:
    """The launcher for `role` if it is there and up to date for this Python; None otherwise."""
    if sys.platform != "win32" or role not in ROLES:
        return None
    folder = target_dir()
    exe = folder / ROLES[role][0]
    try:
        stamp = json.loads((folder / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return exe if exe.is_file() and stamp == _stamp(base_dir()) else None


def exe(role: str, fallback: str | Path) -> Path:
    """The launcher for `role`, or `fallback` (pythonw.exe) when there is none."""
    return path(role) or Path(fallback)


def real_python(exe_path: str | Path) -> Path:
    """pythonw.exe in the same folder for one of our launchers (pip, `-X utf8 -` snippets and the venv check want the
    real thing); any other exe unchanged."""
    p = Path(exe_path)
    if p.name.lower() in {OLD_APP, *(n.lower() for n, _d in ROLES.values())}:
        w = p.with_name("pythonw.exe")
        if w.is_file():
            return w
    return p


def _stamp(base: Path) -> dict:
    """What the launchers were made from: when Python is updated these change and the launchers are remade."""
    out: dict = {"version": list(sys.version_info[:3]), "icon": _icon_stamp()}
    for f in [base / "pythonw.exe", *_dlls(base)]:
        try:
            st = f.stat()
            out[f.name] = [st.st_size, int(st.st_mtime)]
        except OSError:
            out[f.name] = None
    return out


def _icon_stamp() -> list:
    try:
        st = ICON.stat()
        return [st.st_size, int(st.st_mtime)]
    except OSError:
        return []


ICON = Path(__file__).resolve().parent / "app" / "static" / "alice.ico"


# ------------------------------------------------------------------ make
def ensure(check: bool = True) -> dict[str, Path]:
    """Make or refresh the launchers. Returns {role: path} of the ones ready to use ({} off Windows or on failure).
    One process at a time per folder (the core at start and `alice shortcut` may run together): the others wait,
    then find the stamp current and do nothing."""
    if sys.platform != "win32":
        return {}
    with _folder_lock(target_dir()) as locked:
        return _ensure(check) if locked else {}


class _folder_lock:
    """A named mutex for the launcher folder, shared by every process of this user. Waits up to two minutes."""

    def __init__(self, folder: Path):
        import hashlib

        self.name = "Local\\alice-launchers-" + hashlib.sha1(str(folder).lower().encode()).hexdigest()[:16]
        self.handle = None

    def __enter__(self) -> bool:
        import ctypes
        import ctypes.wintypes

        w = ctypes.wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = w.HANDLE
        k.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        self.handle = k.CreateMutexW(None, False, self.name)
        if not self.handle:
            return False
        got = k.WaitForSingleObject(self.handle, 120_000)
        return got in (0, 0x80)  # WAIT_OBJECT_0, WAIT_ABANDONED (a holder died: the files are checked anyway)

    def __exit__(self, *exc) -> None:
        import ctypes

        if self.handle:
            k = ctypes.windll.kernel32  # type: ignore[attr-defined]
            k.ReleaseMutex(ctypes.c_void_p(self.handle))
            k.CloseHandle(ctypes.c_void_p(self.handle))


def _ensure(check: bool) -> dict[str, Path]:
    base, folder = base_dir(), target_dir()
    src = base / "pythonw.exe"
    if not src.is_file():
        return {}
    want = _stamp(base)
    try:
        have = json.loads((folder / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        have = None
    if have == want and all((folder / n).is_file() for n, _d in ROLES.values()):
        return {r: folder / n for r, (n, _d) in ROLES.items()}
    try:
        if folder != base:
            for dll in _dlls(base):
                _replace(dll, folder / dll.name, lambda p: None)
        made = {}
        for role, (name, desc) in ROLES.items():
            dest = folder / name
            _replace(src, dest, lambda p, d=desc, n=name: brand(p, d, original=n))
            made[role] = dest
        if check and not all(_starts(p) for p in made.values()):
            remove(folder)
            restore_shortcuts()  # shortcuts pointed at the launchers would start nothing now
            return {}
        (folder / STAMP).write_text(json.dumps(want), encoding="utf-8")
        return made
    except OSError:
        return {}


def _replace(src: Path, dest: Path, edit) -> None:
    """Copy src to dest through a temp file, edit it, then swap it in. A running launcher can't be overwritten but
    can be renamed, so the old one moves aside (deleted on a later run, when it no longer runs)."""
    # The folder is locked, so a .new file here is what a process that ended halfway left behind.
    for old in (*dest.parent.glob(dest.name + ".old*"), *dest.parent.glob(dest.name + ".new*")):
        try:
            old.unlink()
        except OSError:
            pass  # still running: next time
    tmp = dest.with_name(f"{dest.name}.new{os.getpid()}")
    shutil.copy2(src, tmp)
    edit(tmp)
    if dest.exists():
        try:
            dest.unlink()
        except OSError:
            dest.replace(dest.with_name(f"{dest.name}.old{os.getpid()}"))
    tmp.replace(dest)


def _starts(exe_path: Path) -> bool:
    """Does the launcher run Python and find ALICE? Windows' "missing DLL" box is turned off for the test run."""
    import ctypes

    k = ctypes.windll.kernel32  # type: ignore[attr-defined]
    old = k.SetErrorMode(0x0001 | 0x0002 | 0x8000)  # no critical-error, GP-fault or open-file boxes; inherited
    try:
        r = subprocess.run([str(exe_path), "-c", "import alice, sys; sys.exit(0 if sys.prefix else 1)"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, cwd=str(Path.home()))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        k.SetErrorMode(old)


def remove(folder: Path | None = None) -> None:
    folder = folder or target_dir()
    for name, _d in ROLES.values():
        for f in (folder / name, *folder.glob(name + ".new*")):
            try:
                f.unlink()
            except OSError:
                pass  # absent, or still running
    try:
        (folder / STAMP).unlink()
    except OSError:
        pass  # absent


# ------------------------------------------------------------------ shortcuts made before the launchers
def _marker() -> Path:
    from alice.config import alice_home

    return alice_home() / ".launcher-shortcuts"


def _retargeted() -> str:
    return str(target_dir() / ROLES["app"][0]) + " taskbar"  # with the pinned one


def shortcuts_current() -> bool:
    try:
        return _marker().read_text(encoding="utf-8").strip() == _retargeted()
    except OSError:
        return False


def retarget_shortcuts() -> bool:
    """Point ALICE.lnk (Start menu, desktop, pinned to the taskbar) at alice-app.exe and the autostart entry at alice-core.exe, once per
    launcher folder. Only shortcuts that start this Python's pythonw/python or the app launcher's old name are changed;
    their arguments stay."""
    from alice import winident
    from alice.core import service

    app, core = path("app"), path("core")
    if app is None or core is None:
        return False
    jobs = [(lnk, app) for lnk in winident.shortcut_paths()]
    auto = service.autostart_path()
    if auto.is_file():
        jobs.append((auto, core))
    ours = {str(target_dir() / n).lower() for n in ("pythonw.exe", "python.exe", OLD_APP)} | \
        {str(base_dir() / n).lower() for n in ("pythonw.exe", "python.exe")}

    def q(x: object) -> str:
        return "'" + str(x).replace("'", "''") + "'"

    script = "$w=New-Object -ComObject WScript.Shell;" + "".join(
        f"$s=$w.CreateShortcut({q(lnk)});if(@({','.join(q(o) for o in sorted(ours))}) -contains $s.TargetPath.ToLower())"
        f"{{$s.TargetPath={q(exe_path)};$s.Save()}};" for lnk, exe_path in jobs)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                           timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode != 0:
        return False
    links = [lnk for lnk, _e in jobs if lnk.name == "ALICE.lnk"]
    winident.stamp_shortcut(links)  # saving may drop the AUMID
    winident.refresh_shortcuts(links)
    try:
        _marker().write_text(_retargeted(), encoding="utf-8")
    except OSError:
        pass  # done again next start; harmless
    return True


def restore_shortcuts() -> None:
    """Point ALICE's shortcuts that start one of our launchers back at pythonw.exe (the launchers are gone)."""
    from alice import winident
    from alice.core import service

    pyw = target_dir() / "pythonw.exe"
    if not pyw.is_file():
        pyw = base_dir() / "pythonw.exe"
    links = [*winident.shortcut_paths(), service.autostart_path()]
    ours = sorted(str(target_dir() / n).lower() for n, _d in ROLES.values())

    def q(x: object) -> str:
        return "'" + str(x).replace("'", "''") + "'"

    script = "$w=New-Object -ComObject WScript.Shell;" + "".join(
        f"if(Test-Path -LiteralPath {q(lnk)}){{$s=$w.CreateShortcut({q(lnk)});"
        f"if(@({','.join(q(o) for o in ours)}) -contains $s.TargetPath.ToLower()){{$s.TargetPath={q(pyw)};$s.Save()}}}};"
        for lnk in links)
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                       timeout=60)
        winident.stamp_shortcut([lnk for lnk in links if lnk.name == "ALICE.lnk" and lnk.is_file()])
    except (OSError, subprocess.SubprocessError):
        pass  # nothing more to do; the next successful ensure points them at the launchers again
    try:
        _marker().unlink()  # so a later successful ensure retargets them again
    except OSError:
        pass  # none


# ------------------------------------------------------------------ resources
def version_resource(description: str, version: str, product: str = "ALICE", company: str = "Viox Development",
                     original: str = "") -> bytes:
    """A VS_VERSIONINFO block (what Explorer's Details tab and Task Manager read)."""
    nums = [min(int(x), 0xFFFF) for x in re.findall(r"\d+", version.split("+")[0])][:4] + [0, 0, 0, 0]
    ms, ls = (nums[0] << 16) | nums[1], (nums[2] << 16) | nums[3]
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x00010000, ms, ls, ms, ls, 0x3F, 0, 0x00040004, 1, 0, 0, 0)
    strings = {"CompanyName": company, "FileDescription": description, "FileVersion": version,
               "InternalName": description, "OriginalFilename": original or "", "ProductName": product,
               "ProductVersion": version, "LegalCopyright": "Viox Development"}
    # Siblings start on a 4-byte boundary; a node's length doesn't count the padding after it.
    table = b"".join(_pad(_node(k, (v + "\0").encode("utf-16-le"), wtype=1, value_len=len(v) + 1))
                     for k, v in strings.items())
    sfi = _node("StringFileInfo", b"", _node("040904B0", b"", table, wtype=1), wtype=1)
    vfi = _node("VarFileInfo", b"", _node("Translation", struct.pack("<HH", LANG_EN_US, 1200), wtype=0), wtype=1)
    return _node("VS_VERSION_INFO", fixed, _pad(sfi) + vfi, wtype=0)


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 4)


def _node(key: str, value: bytes, children: bytes = b"", wtype: int = 0, value_len: int | None = None) -> bytes:
    head = _pad(struct.pack("<HHH", 0, len(value) if value_len is None else value_len, wtype)
                + (key + "\0").encode("utf-16-le"))
    body = head + (_pad(value) if children else value)
    body = _pad(body) + children if children else body
    return struct.pack("<H", len(body)) + body[2:]


def icon_resources(ico: bytes, first_id: int = 1) -> tuple[list[tuple[int, bytes]], bytes]:
    """Split an .ico file into RT_ICON images and the RT_GROUP_ICON directory that lists them."""
    _res, kind, count = struct.unpack_from("<HHH", ico, 0)
    if kind != 1 or not count:
        raise ValueError("not an icon file")
    images, group = [], struct.pack("<HHH", 0, 1, count)
    for i in range(count):
        w, h, colors, res, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        images.append((first_id + i, ico[offset:offset + size]))
        group += struct.pack("<BBBBHHIH", w, h, colors, res, planes, bits, size, first_id + i)
    return images, group


def _existing(exe_path: Path) -> list[tuple[int, object, int]]:
    """(type, name, language) of the icons and version info already in the exe, to delete before adding ours."""
    import ctypes
    import ctypes.wintypes

    w = ctypes.wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.LoadLibraryExW.restype = w.HMODULE
    k.LoadLibraryExW.argtypes = [w.LPCWSTR, w.HANDLE, w.DWORD]
    k.FreeLibrary.argtypes = [w.HMODULE]
    found: list[tuple[int, object, int]] = []
    mod = k.LoadLibraryExW(str(exe_path), None, 0x00000002 | 0x00000020)  # as data file, as image resource
    if not mod:
        raise OSError(ctypes.get_last_error(), "could not read the exe's resources")
    name_proc = ctypes.WINFUNCTYPE(w.BOOL, w.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    lang_proc = ctypes.WINFUNCTYPE(w.BOOL, w.HMODULE, ctypes.c_void_p, ctypes.c_void_p, w.WORD, ctypes.c_void_p)
    k.EnumResourceNamesW.argtypes = [w.HMODULE, ctypes.c_void_p, name_proc, ctypes.c_void_p]
    k.EnumResourceLanguagesW.argtypes = [w.HMODULE, ctypes.c_void_p, ctypes.c_void_p, lang_proc, ctypes.c_void_p]
    try:
        for rtype in (RT_ICON, RT_GROUP_ICON, RT_VERSION):
            names: list[object] = []

            def on_name(_m, _t, name, _p, names=names):
                v = name or 0
                names.append(v if v < 0x10000 else ctypes.wstring_at(v))
                return True

            k.EnumResourceNamesW(mod, rtype, name_proc(on_name), None)
            for name in names:
                langs: list[int] = []

                def on_lang(_m, _t, _n, lang, _p, langs=langs):
                    langs.append(int(lang))
                    return True

                key = ctypes.c_void_p(name) if isinstance(name, int) else ctypes.c_wchar_p(name)  # type: ignore[arg-type]
                k.EnumResourceLanguagesW(mod, rtype, key, lang_proc(on_lang), None)
                found.extend((rtype, name, lang) for lang in langs)
    finally:
        k.FreeLibrary(mod)
    return found


def brand(exe_path: Path, description: str, icon: Path | None = None, original: str = "") -> None:
    """Give a copied interpreter ALICE's name and icon: its icons and version info are replaced."""
    import ctypes
    import ctypes.wintypes

    w = ctypes.wintypes

    from alice import __version__

    old = _existing(exe_path)
    images, group = icon_resources((icon or ICON).read_bytes())
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.BeginUpdateResourceW.restype = w.HANDLE
    k.BeginUpdateResourceW.argtypes = [w.LPCWSTR, w.BOOL]
    k.UpdateResourceW.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, w.WORD, ctypes.c_void_p, w.DWORD]
    k.EndUpdateResourceW.argtypes = [w.HANDLE, w.BOOL]
    h = k.BeginUpdateResourceW(str(exe_path), False)
    if not h:
        raise OSError(ctypes.get_last_error(), "could not open the exe to edit")
    ok = True

    def put(rtype: int, name: object, lang: int, data: bytes | None) -> None:
        nonlocal ok
        key = ctypes.c_void_p(name) if isinstance(name, int) else ctypes.c_wchar_p(str(name))
        buf = ctypes.create_string_buffer(data, len(data)) if data else None
        ok = bool(k.UpdateResourceW(h, ctypes.c_void_p(rtype), key, lang, buf, len(data) if data else 0)) and ok

    try:
        for rtype, name, lang in old:
            put(rtype, name, lang, None)
        for i, data in images:
            put(RT_ICON, i, LANG_EN_US, data)
        put(RT_GROUP_ICON, 1, LANG_EN_US, group)
        put(RT_VERSION, 1, LANG_EN_US, version_resource(description, __version__, original=original or exe_path.name))
    finally:
        done = k.EndUpdateResourceW(h, not ok)
    if not ok or not done:
        raise OSError(ctypes.get_last_error(), "could not write the exe's resources")
