"""alice/tools/desktop.py: finding installed apps (match_start_app, find_installed_apps on and off Windows) and the
open_app paths that pick how a target is launched, including installer links that are downloaded instead of opened.

The Start menu, shortcut resolution, the registry (a small fake `winreg` in sys.modules), os.startfile, Popen and
the download are all faked: no real program, browser or download starts, and the tests run the same on Windows,
Linux and macOS."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from alice.tools import desktop, fetch_file
from alice.tools.base import ToolError

HKLM, HKCU = 0x80000002, 0x80000001
UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL_32 = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    monkeypatch.setattr(desktop, "_START_APPS", None)
    monkeypatch.setattr(desktop, "_shortcut_cache", {})


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


class Key:
    def __init__(self, values=None, children=None, default=None):
        self.values = values or {}
        self.children = children or {}
        self.default = default


class FakeWinreg:
    """Just enough of winreg for find_installed_apps: OpenKey, QueryInfoKey, EnumKey, QueryValueEx, QueryValue."""

    HKEY_LOCAL_MACHINE = HKLM
    HKEY_CURRENT_USER = HKCU

    def __init__(self, roots: dict[tuple[int, str], Key]):
        self.roots = roots
        self.opened: list[str] = []

    def OpenKey(self, parent, path):  # noqa: N802 - winreg's own name
        self.opened.append(path)
        if isinstance(parent, Key):
            if path not in parent.children:
                raise OSError(path)
            return parent.children[path]
        if (parent, path) not in self.roots:
            raise OSError(path)
        return self.roots[(parent, path)]

    def QueryInfoKey(self, key):  # noqa: N802
        return (len(key.children), len(key.values), 0)

    def EnumKey(self, key, i):  # noqa: N802
        return list(key.children)[i]

    def QueryValueEx(self, key, name):  # noqa: N802
        if name not in key.values:
            raise OSError(name)
        return (key.values[name], 1)

    def QueryValue(self, key, sub):  # noqa: N802
        default = key.children[sub].default
        if default is None:
            raise OSError(sub)
        return default


def forbid(*_a, **_k):
    raise AssertionError("must not be called")


# ------------------------------------------------------------------ match_start_app


def test_match_start_app_blank_name_does_not_read_the_start_menu(monkeypatch):
    monkeypatch.setattr(desktop, "start_apps", forbid)
    assert desktop.match_start_app("") is None
    assert desktop.match_start_app("  -- ") is None


def test_match_start_app_exact_name_beats_an_earlier_partial_one(monkeypatch):
    apps = [("Spotify Kids", "kids!App"), ("Spotify", "SpotifyAB.Spotify"), ("Not Defteri", "notepad")]
    monkeypatch.setattr(desktop, "start_apps", lambda refresh=False: apps)
    assert desktop.match_start_app("SPOTİFY") == ("Spotify", "SpotifyAB.Spotify")
    assert desktop.match_start_app("kids") == ("Spotify Kids", "kids!App")
    assert desktop.match_start_app("not-defteri") == ("Not Defteri", "notepad")
    assert desktop.match_start_app("whatsapp") is None


def test_match_start_app_uses_the_cached_list(monkeypatch):
    monkeypatch.setattr(desktop, "_START_APPS", [("WhatsApp", "5319275A.WhatsAppDesktop_x!App")])
    monkeypatch.setattr(desktop.subprocess, "run", forbid)
    monkeypatch.setattr(desktop, "IS_WIN", True)
    assert desktop.match_start_app("whatsapp") == ("WhatsApp", "5319275A.WhatsAppDesktop_x!App")


def test_match_start_app_off_windows_finds_nothing(monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    assert desktop.match_start_app("spotify") is None


# ------------------------------------------------------------------ find_installed_apps off Windows


def test_find_installed_apps_off_windows_only_checks_path(monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    asked: list[str] = []
    monkeypatch.setattr(desktop.shutil, "which", lambda n: asked.append(n) or ("/opt/bin/blender" if n == "blender" else None))
    for name in ("start_apps", "_shortcut_files", "_resolve_lnks", "_steam_libraries"):
        monkeypatch.setattr(desktop, name, forbid)
    assert desktop.find_installed_apps("blender") == ["PATH: /opt/bin/blender"]
    assert desktop.find_installed_apps("Blender Studio") == []
    assert asked == ["blender", "Blender Studio"]


# ------------------------------------------------------------------ find_installed_apps on Windows


@pytest.fixture
def win_apps(tmp_path, monkeypatch):
    """A fake Windows install of 'Blender' reachable from every source, plus decoys that must be skipped."""
    monkeypatch.setattr(desktop, "IS_WIN", True)
    t = tmp_path
    files = {
        "path": touch(t / "bin" / "blender.exe"),
        "lnk": touch(t / "Start" / "Blender.lnk"),
        "lnk_web": touch(t / "Start" / "Blender Manual.lnk"),
        "decoy_lnk": touch(t / "Start" / "Notepad.lnk"),
        "folder": touch(t / "pf" / "Blender Foundation" / "Blender 4.2" / "blender.exe"),
        "folder_helper": touch(t / "pf" / "Blender Foundation" / "Blender 4.2" / "blender-crash-handler.exe"),
        "reg_icon": touch(t / "reg" / "blender-launcher.exe"),
        "reg_dir": touch(t / "regdir" / "bin" / "blender-app.exe"),
        "app_paths": touch(t / "apppaths" / "blender-app-path.exe"),
        "local": touch(t / "local" / "Programs" / "blender-lts" / "blender.exe"),
        "steam": touch(t / "steam" / "common" / "Blender" / "blender.exe"),
        "decoy_folder": touch(t / "pf" / "Gimp" / "gimp.exe"),
        "loose_file": touch(t / "pf" / "blender-readme.txt"),  # a file, not a program folder
    }
    monkeypatch.setattr(desktop.shutil, "which", lambda n: str(files["path"]) if n == "blender" else None)
    monkeypatch.setattr(desktop, "start_apps", lambda refresh=False: [("Blender", "BlenderFoundation.Blender"),
                                                                        ("Gimp", "gimp!App")])
    monkeypatch.setattr(desktop, "_shortcut_files", lambda: [files["lnk"], files["lnk_web"], files["decoy_lnk"]])
    resolved: list[list[Path]] = []

    def resolve(lnks):
        resolved.append(list(lnks))
        # the shortcut points at the same exe the Program Files scan finds: it must be listed once
        return {files["lnk"]: str(files["folder"]), files["lnk_web"]: "https://docs.blender.org"}

    monkeypatch.setattr(desktop, "_resolve_lnks", resolve)
    reg = FakeWinreg({
        (HKLM, UNINSTALL): Key(children={
            "{B1}": Key(values={"DisplayName": "Blender 4.2", "DisplayIcon": f'"{files["reg_icon"]}",0',
                                "InstallLocation": str(t / "regdir")}),
            "{G1}": Key(values={"DisplayName": "GIMP 2.10", "DisplayIcon": str(files["decoy_folder"])}),
            "{NONAME}": Key(values={"DisplayIcon": str(files["reg_icon"])}),
            "{BROKEN}": Key(values={"DisplayName": "Blender Old", "InstallLocation": str(t / "gone")}),
        }),
        # the 32-bit Uninstall key is missing on this machine
        (HKCU, UNINSTALL): Key(children={"Blender Bad": Key(values={"DisplayName": "Blender Bad"})}),
        (HKLM, APP_PATHS): Key(children={"blender.exe": Key(default=str(files["app_paths"])),
                                         "gimp.exe": Key(default=str(files["decoy_folder"]))}),
        (HKCU, APP_PATHS): Key(children={"Blender Broken.exe": Key()}),
    })
    monkeypatch.setitem(sys.modules, "winreg", reg)
    monkeypatch.setenv("ProgramFiles", str(t / "pf"))
    monkeypatch.setenv("ProgramW6432", str(t / "pf"))  # same folder twice: scanned once
    monkeypatch.setenv("ProgramFiles(x86)", str(t / "no-such-folder"))
    monkeypatch.setenv("LOCALAPPDATA", str(t / "local"))
    monkeypatch.setattr(desktop, "_steam_libraries", lambda: [t / "steam" / "common"])
    return files, resolved, reg


def test_find_installed_apps_windows_lists_every_source_once(win_apps):
    files, resolved, reg = win_apps
    assert desktop.find_installed_apps("blender") == [
        f"PATH: {files['path']}",
        "Start app (Blender): shell:AppsFolder\\BlenderFoundation.Blender",
        f"shortcut target: {files['folder']}",
        f"shortcut: {files['lnk']}",
        f"shortcut: {files['lnk_web']}",
        f"registry (Blender 4.2): {files['reg_icon']}",
        f"registry (Blender 4.2): {files['reg_dir']}",
        f"App Paths: {files['app_paths']}",
        f"folder: {files['local']}",
        f"folder: {files['steam']}",
    ]
    assert resolved == [[files["lnk"], files["lnk_web"]]]  # only the matching shortcuts are resolved
    assert UNINSTALL_32 in reg.opened  # the missing key was tried and skipped


def test_find_installed_apps_windows_respects_limit(win_apps):
    files, _, _ = win_apps
    assert desktop.find_installed_apps("blender", limit=2) == [
        f"PATH: {files['path']}",
        "Start app (Blender): shell:AppsFolder\\BlenderFoundation.Blender",
    ]


def test_find_installed_apps_windows_without_winreg_still_uses_other_sources(win_apps, monkeypatch):
    files, _, _ = win_apps
    monkeypatch.setitem(sys.modules, "winreg", None)  # import raises ImportError
    found = desktop.find_installed_apps("blender")
    assert not any(line.startswith(("registry", "App Paths")) for line in found)
    assert f"folder: {files['steam']}" in found and f"PATH: {files['path']}" in found


def test_find_installed_apps_windows_blank_name_searches_nothing(monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", True)
    for name in ("start_apps", "_shortcut_files", "_resolve_lnks", "_steam_libraries"):
        monkeypatch.setattr(desktop, name, forbid)
    monkeypatch.setattr(desktop.shutil, "which", forbid)
    assert desktop.find_installed_apps("  ") == []
    assert desktop.find_installed_apps("!?") == []


def test_find_installed_apps_windows_skips_missing_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", True)
    gone = str(tmp_path / "gone" / "app.exe")
    monkeypatch.setattr(desktop.shutil, "which", lambda n: gone)
    monkeypatch.setattr(desktop, "start_apps", lambda refresh=False: [])
    monkeypatch.setattr(desktop, "_shortcut_files", lambda: [])
    monkeypatch.setattr(desktop, "_resolve_lnks", lambda lnks: {})
    monkeypatch.setattr(desktop, "_steam_libraries", lambda: [])
    monkeypatch.setitem(sys.modules, "winreg", FakeWinreg({}))
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(tmp_path / "empty"))
    assert desktop.find_installed_apps("app") == []


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_find_installed_apps_windows_skips_unset_program_folders(blank, tmp_path, monkeypatch):
    """An unset ProgramFiles or LOCALAPPDATA is Path("") == ".": the search used to scan the working folder."""
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop.shutil, "which", lambda n: None)
    monkeypatch.setattr(desktop, "start_apps", lambda refresh=False: [])
    monkeypatch.setattr(desktop, "_shortcut_files", lambda: [])
    monkeypatch.setattr(desktop, "_resolve_lnks", lambda lnks: {})
    monkeypatch.setattr(desktop, "_steam_libraries", lambda: [])
    monkeypatch.setitem(sys.modules, "winreg", FakeWinreg({}))
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
        if blank is None:
            monkeypatch.delenv(var, raising=False)
        else:
            monkeypatch.setenv(var, blank)
    touch(tmp_path / "Blender" / "blender.exe")
    touch(tmp_path / "Programs" / "blender" / "blender.exe")
    monkeypatch.chdir(tmp_path)
    assert desktop.find_installed_apps("blender") == []
    real = touch(tmp_path / "pf" / "Blender" / "blender.exe")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    assert desktop.find_installed_apps("blender") == [f"folder: {real}"]


# ------------------------------------------------------------------ open_app: installer links


@pytest.fixture
def no_launch(monkeypatch):
    monkeypatch.setattr(desktop.subprocess, "Popen", forbid)
    monkeypatch.setattr(desktop.os, "startfile", forbid, raising=False)


@pytest.mark.parametrize("url", ["https://cdn.example.com/Sonora-Setup.exe",
                                 "http://example.com/files/tool.MSI?token=abc#x",
                                 "https://example.com/pack.7z", "HTTPS://example.com/a/b/c.AppImage"])
@pytest.mark.parametrize("win", [True, False])
def test_open_app_downloads_installer_links_instead_of_opening(url, win, monkeypatch, no_launch):
    monkeypatch.setattr(desktop, "IS_WIN", win)
    got: list[str] = []
    monkeypatch.setattr(fetch_file, "download", lambda u, **k: got.append(u) or
                        {"state": "complete", "file": "C:/Users/a/Downloads/x", "bytes": 2_500_000})
    out = desktop.open_app(f"  {url} ")
    assert got == [url]  # the whole link (query included) is downloaded
    assert out.startswith("downloaded (not opened): C:/Users/a/Downloads/x, 2.5 MB")


def test_open_app_installer_download_passes_opened_true(monkeypatch, no_launch):
    calls: list[tuple] = []
    monkeypatch.setattr(fetch_file, "download", lambda u, **k: {"state": "running"})
    monkeypatch.setattr(fetch_file, "describe", lambda d, opened=False: calls.append((d, opened)) or "ok")
    assert desktop.open_app("https://example.com/setup.zip") == "ok"
    assert calls == [({"state": "running"}, True)]


def test_open_app_installer_download_that_breaks_raises(monkeypatch, no_launch):
    monkeypatch.setattr(fetch_file, "download", lambda u, **k: {"state": "interrupted", "error": "disk full"})
    with pytest.raises(ToolError, match="cut off: disk full"):
        desktop.open_app("https://example.com/game.iso")


@pytest.mark.parametrize("target", ["https://example.com/download?file=setup.exe", "https://example.com/setup.exe.html",
                                    "ftp://example.com/setup.exe"])
def test_open_app_other_links_are_not_downloaded(target, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    monkeypatch.setattr(desktop, "IS_MAC", True)
    monkeypatch.setattr(fetch_file, "download", forbid)
    launched: list[list[str]] = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda cmd, **k: launched.append(cmd))
    assert desktop.open_app(target) == f"opened: {target}"
    assert launched == [["open", target]]


# ------------------------------------------------------------------ open_app: Windows launch order


@pytest.fixture
def win_open(monkeypatch):
    """Windows open_app with every lookup empty; each test turns on the one it needs."""
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop.shutil, "which", lambda n: None)
    monkeypatch.setattr(desktop, "_start_menu_lookup", lambda n: None)
    monkeypatch.setattr(desktop, "match_start_app", lambda n: None)
    monkeypatch.setattr(desktop, "find_installed_apps", lambda n: [])
    calls: list[tuple] = []
    monkeypatch.setattr(desktop.os, "startfile", lambda p: calls.append(("startfile", p)), raising=False)
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda cmd, **k: calls.append(("popen", cmd, k)))
    return calls


def test_open_app_windows_uri_opens_directly(win_open, monkeypatch):
    monkeypatch.setattr(desktop, "_start_menu_lookup", forbid)
    assert desktop.open_app("ms-settings:nightlight") == "opened: ms-settings:nightlight"
    assert win_open == [("startfile", "ms-settings:nightlight")]


def test_open_app_windows_existing_file_and_path_command(win_open, tmp_path, monkeypatch):
    doc = touch(tmp_path / "notlar.txt")
    assert desktop.open_app(str(doc)) == f"opened: {doc}"
    monkeypatch.setattr(desktop.shutil, "which", lambda n: r"C:\Windows\notepad.exe" if n == "notepad" else None)
    assert desktop.open_app("notepad") == "opened: notepad"
    assert win_open == [("startfile", str(doc)), ("startfile", r"C:\Windows\notepad.exe")]


@pytest.mark.parametrize("target", [r"shell:AppsFolder\SpotifyAB.Spotify!Spotify", r"SHELL:appsfolder\x!App"])
def test_open_app_windows_apps_folder_target_goes_to_explorer(target, win_open):
    """URI_RX also matches "shell:": the AppsFolder target used to go to os.startfile and never reached explorer.exe."""
    assert desktop.open_app(target) == f"opened: {target}"
    assert win_open == [("popen", ["explorer.exe", target], {})]


def test_open_app_windows_other_shell_folders_still_open_as_uri(win_open):
    assert desktop.open_app("shell:Downloads") == "opened: shell:Downloads"
    assert win_open == [("startfile", "shell:Downloads")]


def test_open_app_windows_start_menu_shortcut(win_open, tmp_path, monkeypatch):
    lnk = tmp_path / "War Thunder.lnk"
    monkeypatch.setattr(desktop, "_start_menu_lookup", lambda n: lnk)
    monkeypatch.setattr(desktop, "match_start_app", forbid)
    assert desktop.open_app("war thunder") == f"opened: War Thunder ({lnk})"
    assert win_open == [("startfile", str(lnk))]


def test_open_app_windows_store_app(win_open, monkeypatch):
    monkeypatch.setattr(desktop, "match_start_app", lambda n: ("WhatsApp", "5319275A.WhatsAppDesktop_x!App"))
    monkeypatch.setattr(desktop, "find_installed_apps", forbid)
    assert desktop.open_app("whatsapp") == "opened: WhatsApp"
    assert win_open == [("popen", ["explorer.exe", "shell:AppsFolder\\5319275A.WhatsAppDesktop_x!App"], {})]


def test_open_app_windows_first_installed_exe(win_open, monkeypatch):
    monkeypatch.setattr(desktop, "find_installed_apps", lambda n: [
        r"Start app (DCS): shell:AppsFolder\dcs!App", r"shortcut: C:\Start\DCS World.lnk",
        r"folder: D:\Games\DCS World\bin\DCS.exe", r"folder: D:\Games\DCS World\bin\DCS_updater.exe"])
    assert desktop.open_app("dcs") == r"opened: D:\Games\DCS World\bin\DCS.exe"
    assert win_open == [("startfile", r"D:\Games\DCS World\bin\DCS.exe")]


def test_open_app_windows_last_resort_start_command(win_open, monkeypatch):
    monkeypatch.setattr(desktop, "find_installed_apps", lambda n: [r"shortcut: C:\Start\Foo.lnk"])
    out = desktop.open_app("foo bar")
    assert "was not found among installed programs" in out
    assert win_open == [("popen", ["cmd", "/c", "start", "", "foo bar"], {"creationflags": 0x08000000})]


def test_open_app_windows_missing_installer_path_is_not_launched(win_open, tmp_path):
    with pytest.raises(ToolError, match="file not found"):
        desktop.open_app(str(tmp_path / "Sonora-Setup.exe"))
    assert win_open == []
