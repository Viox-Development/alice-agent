"""alice/tools/desktop.py: the paths the other desktop tests leave out.

Bringing a window forward on Windows (activate refused, the foreground tricks in force_foreground), the folder and
Start menu reads that fail, the Linux gtk-launch fallback, browser tab navigation, the UI Automation tree's other
backends (AT-SPI, macOS, a window handle) and set_text when a field reverts its value.

pygetwindow, ctypes.windll, pywinauto, pyperclip, the AT-SPI/macOS collectors and every launch are faked, so the tests
run the same on Windows, Linux and macOS and nothing real is opened or clicked."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.tools import desktop
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config
from tests.test_desktop_tool import FakeEl, FakeUIAWin


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(desktop, "time", SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


@pytest.fixture
def keys(monkeypatch):
    """Fake alice.tools.computer: records key presses and typed text."""
    pressed: list[str] = []
    monkeypatch.setitem(sys.modules, "alice.tools.computer", SimpleNamespace(
        press_keys=pressed.append, type_text=lambda t: pressed.append(f"type:{t}"),
        as_number=lambda v, name, kind: kind(v), as_bool=bool))
    return pressed


# ------------------------------------------------------------------ focus_window on Windows


class Win:
    def __init__(self, title, refuse=False):
        self.title, self.refuse = title, refuse
        self.isMinimized = False
        self._hWnd = 77

    def activate(self):
        if self.refuse:
            raise RuntimeError("Error code from Windows: 0")


@pytest.fixture
def gw(monkeypatch):
    wins = [Win("Discord", refuse=True)]
    mod = types.ModuleType("pygetwindow")
    mod.getAllWindows = lambda: wins
    monkeypatch.setitem(sys.modules, "pygetwindow", mod)
    return wins


def test_focus_window_windows_survives_a_refused_activate(gw, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "IS_MAC", False)
    asked: list[int] = []
    monkeypatch.setattr(desktop, "force_foreground", lambda h: asked.append(h) or True)
    assert desktop.focus_window("discord") == "Discord"
    assert asked == [77]  # the refusal is left to the foreground tricks


def test_focus_window_windows_reports_a_window_it_cannot_bring_forward(gw, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "IS_MAC", False)
    monkeypatch.setattr(desktop, "force_foreground", lambda h: False)
    with pytest.raises(ToolError, match="could not bring 'Discord' to the front"):
        desktop.focus_window("Discord")


def test_focus_window_mac_raises_a_refused_activate(gw, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    monkeypatch.setattr(desktop, "IS_MAC", True)
    with pytest.raises(RuntimeError, match="Error code"):
        desktop.focus_window("Discord")


# ------------------------------------------------------------------ force_foreground


class User32:
    """Foreground window state; SetForegroundWindow is refused `refusals` times first."""

    def __init__(self, fg=1, iconic=False, refusals=0, fg_thread=5, switches=False):
        self.switches = switches
        self.fg, self.iconic, self.refusals, self.fg_thread = fg, iconic, refusals, fg_thread
        self.calls: list[tuple] = []

    def GetForegroundWindow(self):
        return self.fg

    def IsIconic(self, h):
        return self.iconic

    def ShowWindow(self, h, cmd):
        self.calls.append(("ShowWindow", h, cmd))

    def keybd_event(self, *a):
        self.calls.append(("keybd_event", *a))

    def SetForegroundWindow(self, h):
        self.calls.append(("SetForegroundWindow", h))
        if self.refusals:
            self.refusals -= 1
        else:
            self.fg = h

    def GetWindowThreadProcessId(self, h, pid):
        return self.fg_thread

    def AttachThreadInput(self, a, b, on):
        self.calls.append(("AttachThreadInput", a, b, on))
        return 1

    def BringWindowToTop(self, h):
        self.calls.append(("BringWindowToTop", h))

    def SwitchToThisWindow(self, h, alt_tab):
        self.calls.append(("SwitchToThisWindow", h))
        if self.switches:
            self.fg = h


@pytest.fixture
def windll(monkeypatch, no_sleep):
    monkeypatch.setattr(desktop, "IS_WIN", True)

    def install(u32, me=9):
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(
            user32=u32, kernel32=SimpleNamespace(GetCurrentThreadId=lambda: me)), raising=False)
        return u32
    return install


def test_force_foreground_window_already_in_front(windll):
    u = windll(User32(fg=42))
    assert desktop.force_foreground(42) is True and u.calls == []


def test_force_foreground_restores_a_minimized_window(windll):
    u = windll(User32(fg=1, iconic=True))
    assert desktop.force_foreground(42) is True
    assert u.calls[0] == ("ShowWindow", 42, 9)
    assert [c[0] for c in u.calls[1:]] == ["keybd_event", "keybd_event", "SetForegroundWindow"]


def test_force_foreground_attaches_to_the_front_thread_when_refused(windll):
    u = windll(User32(fg=1, refusals=1, fg_thread=5), me=9)
    assert desktop.force_foreground(42) is True
    attach = [c for c in u.calls if c[0] == "AttachThreadInput"]
    assert attach == [("AttachThreadInput", 9, 5, True), ("AttachThreadInput", 9, 5, False)]
    assert ("BringWindowToTop", 42) in u.calls


def test_force_foreground_same_thread_is_not_attached_and_refusal_is_reported(windll):
    u = windll(User32(fg=1, refusals=5, fg_thread=9), me=9)
    assert desktop.force_foreground(42) is False
    assert not any(c[0] == "AttachThreadInput" for c in u.calls)


def test_force_foreground_switches_as_alt_tab_does_when_all_else_is_refused(windll):
    u = windll(User32(fg=1, refusals=5, switches=True))
    assert desktop.force_foreground(42) is True and u.calls[-1] == ("SwitchToThisWindow", 42)


# ------------------------------------------------------------------ files, Start menu, Steam


def test_shortcut_roots_follow_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramData", str(tmp_path / "pd"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "ad"))
    monkeypatch.setenv("PUBLIC", str(tmp_path / "pub"))
    roots = desktop._shortcut_roots()
    assert roots[0] == tmp_path / "pd" / r"Microsoft\Windows\Start Menu\Programs"
    assert roots[1] == tmp_path / "ad" / r"Microsoft\Windows\Start Menu\Programs"
    assert roots[2] == Path.home() / "Desktop" and roots[3] == tmp_path / "pub" / "Desktop"


def test_missing_file_lists_the_newest_files_of_the_same_kind(tmp_path):
    for i, name in enumerate(["old.exe", "e.exe", "notes.txt"]):
        f = tmp_path / name
        f.write_text("x", encoding="utf-8")
        t = 1_700_000_000 + i * 60
        os.utime(f, (t, t))
    msg = desktop.missing_file(tmp_path / "Sonora-Setup.exe")
    assert msg.startswith("file not found: ")
    assert "Newest .exe files in the same folder: e.exe, old.exe" in msg and "notes.txt" not in msg


def test_missing_file_in_a_missing_folder_has_no_list(tmp_path):
    assert desktop.missing_file(tmp_path / "nope" / "a.exe") == f"file not found: {tmp_path / 'nope' / 'a.exe'}"


def test_steam_libraries_with_an_unreadable_library_list(tmp_path, monkeypatch):
    steam = tmp_path / "Steam"
    (steam / "steamapps" / "common").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").mkdir()  # reading a folder raises an OSError
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "none"))
    assert desktop._steam_libraries() == [steam / "steamapps" / "common"]


def test_exes_in_skips_a_folder_it_cannot_read(tmp_path, monkeypatch):
    (tmp_path / "locked").mkdir()
    (tmp_path / "app.exe").write_text("", encoding="utf-8")
    real = Path.iterdir

    def iterdir(self):
        if self.name == "locked":
            raise PermissionError("denied")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    assert desktop._exes_in(tmp_path, "app") == [tmp_path / "app.exe"]


def test_start_apps_survives_powershell_failing_to_start(monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "_START_APPS", None)

    def boom(*a, **kw):
        raise subprocess.TimeoutExpired("powershell", 15)

    monkeypatch.setattr(desktop.subprocess, "run", boom)
    assert desktop.start_apps() == [] and desktop._START_APPS == []


def test_find_installed_apps_skips_folders_it_cannot_list(tmp_path, monkeypatch):
    """A Program Files folder (or one of its subfolders) that can't be listed is skipped; the rest is still read."""
    pf, pf86 = tmp_path / "pf", tmp_path / "pf86"
    (pf / "Locked Vendor").mkdir(parents=True)
    (pf86 / "Blender Foundation" / "Blender 4.2").mkdir(parents=True)
    exe = pf86 / "Blender Foundation" / "Blender 4.2" / "blender.exe"
    exe.write_text("", encoding="utf-8")
    for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ProgramFiles", str(pf))
    monkeypatch.setenv("ProgramFiles(x86)", str(pf86))
    monkeypatch.setenv("ProgramW6432", str(tmp_path / "w6432"))
    (tmp_path / "w6432").mkdir()
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop.shutil, "which", lambda n: None)
    monkeypatch.setattr(desktop, "start_apps", lambda refresh=False: [])
    monkeypatch.setattr(desktop, "_shortcut_files", lambda: [])
    monkeypatch.setattr(desktop, "_steam_libraries", lambda: [])
    monkeypatch.setitem(sys.modules, "winreg", None)  # no registry
    real = Path.iterdir

    def iterdir(self):
        if self.name in ("Locked Vendor", "w6432"):
            raise PermissionError("denied")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    assert desktop.find_installed_apps("blender") == [f"folder: {exe}"]


# ------------------------------------------------------------------ open_app on Linux


def test_open_app_linux_uses_gtk_launch_for_a_desktop_entry(monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    monkeypatch.setattr(desktop, "IS_MAC", False)
    monkeypatch.setattr(desktop.shutil, "which", lambda n: "/usr/bin/gtk-launch" if n == "gtk-launch" else None)
    started: list[list[str]] = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda argv, **kw: started.append(argv))
    assert desktop.open_app("org.gnome.Calculator") == "opened: org.gnome.Calculator"
    assert started == [["gtk-launch", "org.gnome.Calculator"]]


# ------------------------------------------------------------------ browser tabs


@pytest.mark.parametrize("target,key", [
    ("https://www.youtube.com/results?search_query=x", "youtube"), ("mail.google.com", "gmail"),
    ("x.com/home", "/ x"), ("http://localhost:8080/", "localhost"), ("github.com", "github"),
    ("kedi videoları", None), ("notes", None),
])
def test_site_key(target, key):
    assert desktop.site_key(target) == key


@pytest.mark.parametrize("target,root", [
    ("youtube.com", True), ("https://www.youtube.com/", True), ("youtube.com/watch?v=1", False),
])
def test_is_site_root(target, root):
    assert desktop.is_site_root(target) is root


def test_active_title_reads_the_active_window(monkeypatch):
    mod = types.ModuleType("pygetwindow")
    mod.getActiveWindow = lambda: SimpleNamespace(title="Gmail - Opera")
    monkeypatch.setitem(sys.modules, "pygetwindow", mod)
    assert desktop.active_title() == "Gmail - Opera"
    mod.getActiveWindow = lambda: SimpleNamespace(title=None)
    assert desktop.active_title() == ""
    mod.getActiveWindow = lambda: None
    assert desktop.active_title() == ""


def test_switch_tab_already_on_the_wanted_tab(monkeypatch, no_sleep, keys):
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    monkeypatch.setattr(desktop, "active_title", lambda: "Gmail - Inbox - Opera")
    assert desktop.switch_tab("gmail", "Opera") == "Gmail - Inbox - Opera"
    assert keys == []


def test_current_tab_url_without_pyperclip(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyperclip", None)
    monkeypatch.setitem(sys.modules, "alice.tools.computer", SimpleNamespace(press_keys=lambda k: None))
    with pytest.raises(ToolError, match="pyperclip is not installed"):
        desktop.current_tab_url("Opera")


def test_current_tab_url_when_the_clipboard_cannot_be_read_or_restored(monkeypatch, no_sleep, keys):
    clip = {"v": ""}

    def paste():
        if "copied" not in clip:
            raise RuntimeError("clipboard busy")
        return clip["v"]

    def copy(t):
        clip["copied"] = True
        clip["v"] = t

    def press(k):
        keys.append(k)
        if k == "ctrl+c":
            clip["v"] = "https://a.com"

    monkeypatch.setitem(sys.modules, "pyperclip", SimpleNamespace(paste=paste, copy=copy))
    monkeypatch.setitem(sys.modules, "alice.tools.computer", SimpleNamespace(press_keys=press))
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    assert desktop.current_tab_url("Opera") == "https://a.com"  # nothing to restore: the old content was unreadable

    restored: list[str] = []

    def copy_fails_on_restore(t):
        if t == "old":
            restored.append(t)
            raise RuntimeError("clipboard busy")
        clip["v"] = t

    clip["v"] = "old"
    monkeypatch.setitem(sys.modules, "pyperclip", SimpleNamespace(paste=lambda: clip["v"], copy=copy_fails_on_restore))
    assert desktop.current_tab_url("Opera") == "https://a.com"
    assert restored == ["old"]


@pytest.fixture
def browser(monkeypatch, no_sleep, keys):
    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    tabs: dict = {"found": None, "front": "Inbox - Opera"}
    monkeypatch.setattr(desktop, "switch_tab", lambda want, title: tabs["found"])
    monkeypatch.setattr(desktop, "active_title", lambda: tabs["front"])
    return tabs


def test_navigate_tab_switches_to_an_open_site(browser, keys):
    browser["found"] = "YouTube - Opera"
    assert desktop.navigate_tab("youtube.com", "Opera") == "switched to the already open tab: YouTube - Opera"
    assert keys == []


def test_navigate_tab_uses_the_open_site_tab_for_a_deeper_address(browser, keys):
    browser["found"] = "YouTube - Opera"
    out = desktop.navigate_tab("youtube.com/watch?v=1", "Opera")
    assert out == "opened in the open 'YouTube - Opera' tab: youtube.com/watch?v=1"
    assert keys == ["ctrl+l", "type:youtube.com/watch?v=1", "enter"]


def test_navigate_tab_uses_a_blank_front_tab(browser, keys):
    browser["front"] = "Speed Dial - Opera"
    assert desktop.navigate_tab("github.com", "Opera") == "opened in the front tab: github.com"
    assert keys[0] == "ctrl+l"


def test_navigate_tab_opens_a_new_tab_over_a_page(browser, keys):
    assert desktop.navigate_tab("kedi videoları", "Opera").startswith("searched the web for 'kedi videoları' in a new tab")
    assert keys[0] == "ctrl+t"


def test_navigate_tab_forced_tab_choice_skips_the_search(browser, keys, monkeypatch):
    monkeypatch.setattr(desktop, "switch_tab", lambda want, title: pytest.fail("no tab search when new_tab is given"))
    assert desktop.navigate_tab("github.com", "Opera", new_tab=False) == "opened in the front tab: github.com"


def test_navigate_tab_names_the_default_browser(browser, monkeypatch):
    monkeypatch.setattr(desktop, "browser_window_title", lambda: "Firefox")
    assert "'kedi'" in desktop.navigate_tab("kedi")


# ------------------------------------------------------------------ UI Automation tree


def test_foreground_uia_without_title_uses_the_foreground_handle(monkeypatch):
    win = FakeUIAWin([], "Front")
    seen: list[int] = []

    def window(handle):
        seen.append(handle)
        return SimpleNamespace(wrapper_object=lambda: win)

    mod = types.ModuleType("pywinauto")
    mod.Desktop = lambda backend: SimpleNamespace(window=window)
    monkeypatch.setitem(sys.modules, "pywinauto", mod)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 31)),
                        raising=False)
    assert desktop._foreground_uia("  ") is win and seen == [31]


@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_collect_ui_elements_other_backends(system, ctx, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    monkeypatch.setattr(desktop, "IS_MAC", system == "darwin")
    monkeypatch.setattr(desktop.sys, "platform", system)
    items = [{"id": 1, "role": "push button", "name": "OK", "value": "", "enabled": True}]
    collector = SimpleNamespace(collect=lambda title, limit, budget: ("Dialog", items, {1: "el"}))
    monkeypatch.setitem(sys.modules, "alice.tools.atspi" if system == "linux" else "alice.tools.macax", collector)
    import alice.tools as tools_pkg

    monkeypatch.setattr(tools_pkg, "atspi" if system == "linux" else "macax", collector, raising=False)
    assert desktop.collect_ui_elements(ctx, "Dialog", 10) == ("Dialog", items)
    assert ctx.state["ui_elems"] == {1: "el"} and ctx.state["ui_items"] == {1: items[0]}

    def broken(title, limit, budget):
        raise RuntimeError("accessibility is off")

    collector.collect = broken
    with pytest.raises(ToolError, match="accessibility is off"):
        desktop.collect_ui_elements(ctx)


def test_collect_ui_elements_by_handle_with_eager_descendants(ctx, monkeypatch):
    """A window handle skips the title search; a wrapper without iter_descendants (older pywinauto) is read with
    descendants(), with or without a depth argument."""

    class Eager:
        def __init__(self, els, takes_depth):
            self.els, self.takes_depth = els, takes_depth

        def descendants(self, **kw):
            if kw and not self.takes_depth:
                raise TypeError("unexpected keyword argument 'depth'")
            return self.els

        def window_text(self):
            return "Discord"

    wins = {7: Eager([FakeEl("Button", "Gönder")], True), 8: Eager([FakeEl("Button", "Ara")], False)}
    mod = types.ModuleType("pywinauto")
    mod.Desktop = lambda backend: SimpleNamespace(
        window=lambda handle: SimpleNamespace(wrapper_object=lambda: wins[handle]))
    monkeypatch.setitem(sys.modules, "pywinauto", mod)
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "_foreground_uia", lambda t: pytest.fail("the handle is used, not the title"))
    assert desktop.collect_ui_elements(ctx, hwnd=7)[1][0]["name"] == "Gönder"
    assert desktop.collect_ui_elements(ctx, hwnd=8)[1][0]["name"] == "Ara"


def test_collect_ui_elements_stops_when_the_time_is_up(ctx, monkeypatch):
    clock = iter([0.0, 0.1, 99.0, 99.0])
    monkeypatch.setattr(desktop, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda s: None))
    monkeypatch.setattr(desktop, "IS_WIN", True)
    els = [FakeEl("Button", "Bir"), FakeEl("Button", "İki")]
    monkeypatch.setattr(desktop, "_foreground_uia", lambda t: FakeUIAWin(els))
    _, items = desktop.collect_ui_elements(ctx, budget=5)
    assert [i["name"] for i in items] == ["Bir"]


def test_collect_ui_elements_unreadable_field_value_and_window_text(ctx, monkeypatch):
    class Unreadable(FakeEl):
        def get_value(self):
            raise RuntimeError("pattern not supported")

    class TextOnly(FakeEl):  # no value pattern: the field's window text is its value
        def __getattribute__(self, name):
            if name == "get_value":
                raise AttributeError(name)
            return super().__getattribute__(name)

        def __getattr__(self, name):
            if name == "get_value":
                raise AttributeError(name)
            return super().__getattr__(name)

        def window_text(self):
            return "merhaba"

    els = [Unreadable("Edit", "Ara"), TextOnly("ComboBox", "Dil")]
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "_foreground_uia", lambda t: FakeUIAWin(els))
    _, items = desktop.collect_ui_elements(ctx)
    assert [(i["name"], i["value"]) for i in items] == [("Ara", ""), ("Dil", "merhaba")]


def test_format_ui_shows_values_and_disabled_elements():
    items = [{"id": 1, "role": "Edit", "name": "", "value": "42", "enabled": True},
             {"id": 2, "role": "Button", "name": "Kaydet", "value": "", "enabled": False}]
    assert desktop.format_ui("W", items).splitlines() == ["window: W", "[1] Edit value='42'",
                                                          "[2] Button 'Kaydet' (disabled)"]


# ------------------------------------------------------------------ ui_act set_text and type


class Field(FakeEl):
    """An Edit field; `reverts` makes it go back to its old value after set_edit_text (Explorer's address bar)."""

    def __init__(self, value="", reverts=False, unreadable=False, set_fails=False, click_fails=False):
        super().__init__("Edit", "Adres")
        self._value, self.reverts, self.unreadable = value, reverts, unreadable
        self.set_fails, self.click_fails = set_fails, click_fails

    def set_edit_text(self, text):
        self.calls.append(("set_edit_text", text))
        if self.set_fails:
            raise RuntimeError("ValuePattern not supported")
        if not self.reverts:
            self._value = text

    def get_value(self):
        if self.unreadable:
            raise RuntimeError("no value")
        return self._value

    def click_input(self):
        self.calls.append(("click_input",))
        if self.click_fails:
            raise RuntimeError("element is off screen")


def act(ctx, el, action="set_text", text="C:/Oyunlar"):
    ctx.state["ui_elems"] = {1: el}
    ctx.state["ui_items"] = {1: {"role": "Edit", "name": "Adres"}}
    return desktop.ui_act(ctx, 1, action, text)


def test_set_text_kept_by_the_field_is_not_typed_again(ctx, no_sleep, keys):
    el = Field("C:/Users")
    assert act(ctx, el) == "set_text -> [1] Edit 'Adres'"
    assert keys == []


def test_set_text_with_an_unreadable_value_is_assumed_kept(ctx, no_sleep, keys):
    act(ctx, Field(unreadable=True))
    assert keys == []


@pytest.mark.parametrize("mac", [False, True])
def test_set_text_reverted_by_the_field_is_typed(ctx, no_sleep, keys, monkeypatch, mac):
    monkeypatch.setattr(desktop, "IS_WIN", False)
    monkeypatch.setattr(desktop, "IS_MAC", mac)
    el = Field("C:/Users", reverts=True)
    act(ctx, el)
    assert el.calls[-1] == ("click_input",)
    assert keys == ["command+a" if mac else "ctrl+a", "type:C:/Oyunlar"]


def test_set_text_that_fails_falls_back_to_focus_and_typing(ctx, no_sleep, keys, monkeypatch):
    monkeypatch.setattr(desktop, "IS_WIN", True)
    el = Field(set_fails=True, click_fails=True)
    act(ctx, el)
    assert el.calls[-1] == ("set_focus",)
    assert keys == ["ctrl+a", "type:C:/Oyunlar"]


def test_edit_value_without_get_value_reads_window_text():
    assert desktop._edit_value(SimpleNamespace(window_text=lambda: None)) is None
    assert desktop._edit_value(SimpleNamespace(window_text=lambda: 5)) == "5"


def test_type_focuses_then_types(ctx, no_sleep, keys):
    el = Field()
    act(ctx, el, "type", None)
    assert el.calls == [("set_focus",)] and keys == ["type:"]


# ------------------------------------------------------------------ tool wrappers


def test_ui_elements_with_an_action_acts_right_away(ctx, monkeypatch):
    seen: list[tuple] = []
    monkeypatch.setattr(desktop, "ui_act", lambda c, eid, action, text: seen.append((eid, action, text)) or "done")
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda *a: pytest.fail("no listing when acting"))
    assert desktop.UIElements().run(ctx, action="click", element_id=3).text == "done"
    assert seen == [(3, "click", None)]


def test_clipboard_history_newest_first(ctx, monkeypatch):
    from alice.core import clipwatch

    ts = time.mktime((2026, 12, 12, 9, 5, 0, 0, 0, -1))
    monkeypatch.setattr(clipwatch, "load", lambda: [{"ts": ts, "text": "ilk"}, {"ts": ts + 60, "text": "x" * 400}])
    out = desktop.Clipboard().run(ctx, "history").text.splitlines()
    assert out == ["09:06 | " + "x" * 300, "09:05 | ilk"]
    monkeypatch.setattr(clipwatch, "load", lambda: [])
    assert "clipboard history is empty" in desktop.Clipboard().run(ctx, "history").text
