"""app/window: the paths the other tests don't reach (browser candidates per platform, the core watcher, game mode,
the pywebview and app-mode windows, the plain browser fallback, the Linux desktop folder and the macOS errors)."""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path, PurePosixPath

import pytest

from alice.app import window


# --- browser candidates ----------------------------------------------------------------------------------------------


def test_browser_candidates_on_windows_look_in_program_files_and_keep_existing_ones(monkeypatch, tmp_path):
    # Built the same way as the module does: nested folders on Windows, one file name with backslashes elsewhere.
    edge = Path(tmp_path / "pf86") / r"Microsoft\Edge\Application\msedge.exe"
    edge.parent.mkdir(parents=True, exist_ok=True)
    edge.write_text("", encoding="utf-8")
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "pf86"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.setenv("LOCALAPPDATA", "")
    monkeypatch.setattr(window.shutil, "which", lambda name: None)
    assert window._browser_candidates() == [str(edge)]


def test_browser_candidates_on_macos_and_from_path(monkeypatch):
    chrome_app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    edge_app = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    chromium = "/opt/bin/chromium"
    checked = []

    class FakePath:
        # A real macOS runner has Chrome in /Applications, so existence is faked rather than read from the disk.
        def __init__(self, p):
            self.p = p
            checked.append(p)

        def exists(self):
            return self.p in (chrome_app, chromium)

    monkeypatch.setattr(window, "Path", FakePath)
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(window.shutil, "which", lambda name: chromium if name == "chromium" else None)
    assert window._browser_candidates() == [chrome_app, chromium]
    assert checked == [chrome_app, edge_app, chromium]


def test_browser_candidates_drop_a_path_entry_that_is_gone(monkeypatch, tmp_path):
    monkeypatch.setattr(window.sys, "platform", "linux")
    monkeypatch.setattr(window.shutil, "which", lambda name: str(tmp_path / "missing") if name == "msedge" else None)
    assert window._browser_candidates() == []


# --- the core watcher ------------------------------------------------------------------------------------------------


class RunNow:
    """threading.Thread stand-in that runs the target in the caller, so the watcher loop is deterministic."""

    def __init__(self, target, daemon=None, name=None):
        self.target, self.daemon, self.name = target, daemon, name

    def start(self):
        self.target()


@pytest.fixture
def watcher(monkeypatch):
    monkeypatch.setattr(window.WindowRest, "start", lambda self: False)  # its loop ends with the window, not by itself
    monkeypatch.setattr(window.threading, "Thread", RunNow)
    monkeypatch.setattr(window.time, "sleep", lambda s: None)


def test_watch_survives_a_watcher_error_follows_a_new_address_then_closes(watcher):
    answers = iter([RuntimeError("core busy"), "", "http://127.0.0.1:9000/", None])
    loaded, closed = [], []

    def watch():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    window._watch(watch, lambda: closed.append(True), loaded.append)
    assert loaded == ["http://127.0.0.1:9000/"] and closed == [True]


def test_watch_stops_quietly_when_the_window_is_already_gone(watcher):
    calls = []

    def load(url):
        calls.append(url)
        raise RuntimeError("window destroyed")

    window._watch(lambda: "http://127.0.0.1:9001/", lambda: pytest.fail("must not close"), load)
    assert calls == ["http://127.0.0.1:9001/"]


def test_watch_stops_when_close_fails(watcher):
    def close():
        raise RuntimeError("window destroyed")

    window._watch(lambda: None, close, lambda url: pytest.fail("must not load"))


# --- game mode -------------------------------------------------------------------------------------------------------


def test_gaming_is_false_when_the_core_state_cannot_be_read(monkeypatch):
    from alice.core import service

    def broken():
        raise OSError("state file locked")

    monkeypatch.setattr(service, "read_state", broken)
    assert window.gaming() is False


def test_gaming_is_true_only_for_a_running_core_in_flight_mode(monkeypatch):
    from alice.core import service

    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "mode": "flight"})
    assert window.gaming() is True
    monkeypatch.setattr(service, "read_state", lambda: {"running": False, "mode": "flight"})
    assert window.gaming() is False


# --- pywebview -------------------------------------------------------------------------------------------------------


class FakeWin:
    def __init__(self):
        self.loaded = []
        self.destroyed = False

    def load_url(self, url):
        self.loaded.append(url)

    def destroy(self):
        self.destroyed = True


def fake_webview(monkeypatch, *, settings=None, start=None):
    seen = {"create": None, "start": []}
    win = FakeWin()

    def create_window(title, url, **kw):
        seen["create"] = (title, url, kw)
        return win

    def default_start(**kw):
        seen["start"].append(kw)

    mod = types.SimpleNamespace(create_window=create_window, start=start or default_start)
    if settings is not None:
        mod.settings = settings
    monkeypatch.setitem(sys.modules, "webview", mod)
    return seen, win


def test_webview_window_allows_downloads_and_follows_the_core(monkeypatch, watcher):
    settings = {}
    seen, win = fake_webview(monkeypatch, settings=settings)
    answers = iter(["http://127.0.0.1:9100/", None])
    assert window.open_window("http://127.0.0.1:9000/", watch=lambda: next(answers), quiet=True) == "webview"
    title, url, kw = seen["create"]
    assert (title, url) == ("ALICE", "http://127.0.0.1:9000/")
    assert kw["minimized"] is True and kw["min_size"] == (820, 560)
    assert settings["ALLOW_DOWNLOADS"] is True
    assert win.loaded == ["http://127.0.0.1:9100/"] and win.destroyed
    assert len(seen["start"]) == 1


def test_webview_start_without_an_icon_argument_on_an_old_pywebview(monkeypatch):
    calls = []

    def start(**kw):
        calls.append(kw)
        if kw:
            raise TypeError("start() got an unexpected keyword argument 'icon'")

    fake_webview(monkeypatch, start=start)
    assert window.open_window("http://127.0.0.1:9000/", quiet=False) == "webview"
    assert calls[-1] == {}


def test_webview_without_settings_dict_still_opens(monkeypatch):
    seen, _win = fake_webview(monkeypatch, settings="not a dict")
    assert window.open_window("http://127.0.0.1:9000/", prefer="webview", quiet=False) == "webview"
    assert seen["create"][2]["minimized"] is False


def test_prefer_webview_without_pywebview_raises(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)  # import webview -> ImportError
    with pytest.raises(ImportError):
        window.open_window("http://127.0.0.1:9000/", prefer="webview", quiet=False)


# --- app mode --------------------------------------------------------------------------------------------------------


class FakeProc:
    def __init__(self, on_wait=None):
        self.on_wait = on_wait
        self.terminated = False

    def wait(self):
        if self.on_wait:
            self.on_wait()

    def terminate(self):
        self.terminated = True


def test_app_mode_reopens_with_the_new_address_when_the_core_restarts(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "webview", None)
    monkeypatch.setattr(window, "_browser_candidates", lambda: ["/usr/bin/chromium"])
    monkeypatch.setattr(window, "alice_home", lambda: tmp_path)
    monkeypatch.setattr(window.sys, "platform", "linux")
    hooks = {}
    monkeypatch.setattr(window, "_watch", lambda watch, close, load: hooks.update(close=close, load=load))
    launched = []

    def popen(cmd, **kw):
        launched.append((cmd, kw))
        if len(launched) == 1:
            # The core came back on another port while the first window was open.
            return FakeProc(on_wait=lambda: hooks["load"]("http://127.0.0.1:9200/"))
        return FakeProc()

    monkeypatch.setattr(window.subprocess, "Popen", popen)
    assert window.open_window("http://127.0.0.1:9000/", prefer="app", watch=lambda: "", quiet=True) == "app"
    assert [c[1] for c in (cmd for cmd, _kw in launched)] == ["--app=http://127.0.0.1:9000/", "--app=http://127.0.0.1:9200/"]
    first_cmd, first_kw = launched[0]
    assert "--password-store=basic" in first_cmd and "--start-minimized" in first_cmd
    assert first_kw == {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    assert (tmp_path / "app-window").is_dir()


def test_app_mode_close_hook_terminates_the_window(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "webview", None)
    monkeypatch.setattr(window, "_browser_candidates", lambda: ["/usr/bin/chromium"])
    monkeypatch.setattr(window, "alice_home", lambda: tmp_path)
    monkeypatch.setattr(window.sys, "platform", "darwin")
    hooks = {}
    monkeypatch.setattr(window, "_watch", lambda watch, close, load: hooks.update(close=close))
    procs, launched = [], []

    def popen(cmd, **kw):
        launched.append((cmd, kw))
        p = FakeProc(on_wait=lambda: hooks["close"]())
        procs.append(p)
        return p

    monkeypatch.setattr(window.subprocess, "Popen", popen)
    assert window.open_window("http://127.0.0.1:9000/", prefer="app", watch=lambda: None, quiet=False) == "app"
    assert procs[0].terminated and len(launched) == 1
    cmd, kw = launched[0]
    assert "--password-store=basic" not in cmd and "--start-minimized" not in cmd and kw == {}


# --- the plain browser -----------------------------------------------------------------------------------------------


def test_browser_fallback_waits_until_ctrl_c(monkeypatch):
    opened = []
    monkeypatch.setattr(window.webbrowser, "open", opened.append)

    def sleep(s):
        raise KeyboardInterrupt

    monkeypatch.setattr(window.time, "sleep", sleep)
    monkeypatch.setattr(window, "_browser_candidates", lambda: [])
    assert window.open_window("http://127.0.0.1:9000/", prefer="app", quiet=False) == "browser"
    assert opened == ["http://127.0.0.1:9000/"]


def test_browser_only_skips_webview_and_app_mode(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=lambda *a, **k: pytest.fail("no webview")))
    monkeypatch.setattr(window, "_browser_candidates", lambda: pytest.fail("no app mode"))
    monkeypatch.setattr(window.webbrowser, "open", lambda url: None)
    monkeypatch.setattr(window.time, "sleep", lambda s: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert window.open_window("http://127.0.0.1:9000/", prefer="browser", quiet=False) == "browser"


# --- the Linux desktop folder ----------------------------------------------------------------------------------------


def fake_run(stdout="", returncode=0, exc=None):
    def run(cmd, **kw):
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    return run


def test_desktop_dir_uses_the_localised_folder(monkeypatch, tmp_path):
    desk = tmp_path / "Masaüstü"
    desk.mkdir()
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.subprocess, "run", fake_run(stdout=f"{desk}\n"))
    assert window._desktop_dir() == desk


def test_desktop_dir_falls_back_to_desktop_when_xdg_user_dir_is_missing(monkeypatch, tmp_path):
    (tmp_path / "Desktop").mkdir()
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.subprocess, "run", fake_run(exc=FileNotFoundError("xdg-user-dir")))
    assert window._desktop_dir() == tmp_path / "Desktop"


def test_desktop_dir_falls_back_when_xdg_user_dir_fails(monkeypatch, tmp_path):
    (tmp_path / "Desktop").mkdir()
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.subprocess, "run", fake_run(returncode=1))
    assert window._desktop_dir() == tmp_path / "Desktop"


def test_desktop_dir_is_none_when_it_points_at_home_or_does_not_exist(monkeypatch, tmp_path):
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.subprocess, "run", fake_run(stdout=f"{tmp_path}\n"))
    assert window._desktop_dir() is None
    monkeypatch.setattr(window.subprocess, "run", fake_run(stdout=""))
    assert window._desktop_dir() is None  # ~/Desktop doesn't exist either


def test_linux_shortcut_refreshes_the_menu_database(monkeypatch, tmp_path):
    monkeypatch.setattr(window.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(window, "_desktop_dir", lambda: None)
    monkeypatch.setattr(window.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "update-desktop-database" else None)
    calls = []
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    made = window.create_shortcut()
    assert made == [tmp_path / "share" / "applications" / "alice.desktop"]
    assert ["update-desktop-database", str(tmp_path / "share" / "applications")] in calls


# --- macOS and other platforms ---------------------------------------------------------------------------------------


def test_mac_shortcut_without_osacompile(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(window.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="osacompile"):
        window.create_shortcut()


def test_mac_shortcut_reports_osacompile_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/osacompile")
    monkeypatch.setattr(window.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="syntax error\n"))
    with pytest.raises(RuntimeError, match="syntax error"):
        window.create_shortcut()
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr=None))
    with pytest.raises(RuntimeError):
        window.create_shortcut()


def test_shortcut_on_an_unknown_platform(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "freebsd14")
    with pytest.raises(RuntimeError):
        window.create_shortcut()


def test_windows_shortcut_survives_a_missing_icon_cache_tool(monkeypatch, tmp_path):
    monkeypatch.setattr(window.sys, "platform", "win32")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[0])
        if cmd[0] == "ie4uinit.exe":
            raise FileNotFoundError("ie4uinit.exe")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{tmp_path / 'ALICE.lnk'}\n\n", stderr="")

    monkeypatch.setattr(window.subprocess, "run", run)
    assert window.create_shortcut() == [tmp_path / "ALICE.lnk"]
    assert calls == ["powershell", "ie4uinit.exe"]


def test_linux_shortcut_on_the_desktop_is_marked_trusted_for_gnome(monkeypatch, tmp_path):
    desk = tmp_path / "Desktop"
    desk.mkdir()
    monkeypatch.setattr(window.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(window, "_desktop_dir", lambda: desk)
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/gio" if name == "gio" else None)
    calls = []
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    made = window.create_shortcut()
    assert desk / "alice.desktop" in made
    assert calls == [["gio", "set", str(desk / "alice.desktop"), "metadata::trusted", "true"]]


def test_exec_arg_quotes_a_path_with_a_space():
    # Argument quoting, then the string-level escape doubles the backslash in front of the quote.
    assert window._exec_arg(PurePosixPath('/opt/my "py"/python')) == '"/opt/my \\\\"py\\\\"/python"'


def test_mac_shortcut_returns_the_app_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/osacompile")
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""))
    assert window.create_shortcut() == [tmp_path / "Applications" / "ALICE.app"]
