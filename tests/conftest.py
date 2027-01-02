from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import subprocess
import tempfile
import threading
import weakref
import webbrowser
from pathlib import Path
from typing import Any, Callable

import pytest

from tests import temp_folders

# What a run writes to the temp folder is in one folder per process, which is gone when the run is over (#1967): three
# folders of every process stayed there for good, beside the logs of its commands. The workers of pytest-xdist get these
# two variables from the controller: the names of their folders then begin like its own, and it removes those of a worker
# that was ended by force. pytest's own folders (tmp_path) stay where they always are.
_system_temp = os.environ.setdefault("ALICE_TESTS_TEMP", tempfile.gettempdir())
_run = int(os.environ.setdefault("ALICE_TESTS_RUN", str(os.getpid())))
_own_folder = temp_folders.make("alice-tests-", _run, _system_temp)
_tmp_paths: list[Path] = []  # pytest's folder for the tmp_path of every test


def _end_of_run() -> None:
    if os.getpid() == _run:
        mine = re.compile(rf"alice-tests-{_run}-[a-z0-9_]{{8}}")
        temp_folders.finish([folder for folder, _ in temp_folders.found(mine, _system_temp)] + _tmp_paths)


atexit.register(_end_of_run)


def _own(name: str) -> str:
    (_own_folder / name).mkdir()
    return str(_own_folder / name)


os.environ.setdefault("PYTEST_DEBUG_TEMPROOT", _system_temp)
os.environ["TMPDIR"] = os.environ["TEMP"] = os.environ["TMP"] = tempfile.tempdir = _own("t")  # short: a socket's path is

# The fixture below gives every test its own home, but a thread that outlives its test finds the environment restored:
# chats, workflow runs and a model measurement of tests ended up in the real ~/.alice. Now they find this one.
os.environ["ALICE_HOME"] = _own("home")
os.environ["ALICE_KASA"] = "0"  # no memory vault install per test (tests/test_kasa.py turns it on)

# Nor is the Startup folder (or ~/.config/autostart) of this computer a test's: service.autostart_path() leads here.
os.environ["APPDATA"] = _own("appdata")
os.environ["XDG_CONFIG_HOME"] = _own("config")

# socketserver's serve_forever checks for shutdown() every 0.5 s, so every test that stopped a server (the app server,
# the site preview, login callbacks) waited up to half a second in its teardown: about 250 tests, two minutes of the
# suite. Tests poll every 50 ms instead; the servers themselves keep their own interval.
import socketserver  # noqa: E402

_real_serve_forever = socketserver.BaseServer.serve_forever


def _serve_forever_quick_stop(self, poll_interval=0.05):
    return _real_serve_forever(self, min(poll_interval, 0.05))


socketserver.BaseServer.serve_forever = _serve_forever_quick_stop  # type: ignore[method-assign]

import alice.config  # noqa: E402

# ...and one that outlives its test into the next finds that one's home. A chat still ending its turn saved itself there,
# and the next test opened it as its own: ALICE Live's chat has one fixed name, so a test found an answer of another
# model in it that nobody had given there (#1721). Such a thread keeps the home of its own test. Set here, before
# anything else in ALICE takes the function by name.
_homes: "weakref.WeakKeyDictionary[threading.Thread, Path]" = weakref.WeakKeyDictionary()
_home_now = alice.config.alice_home
_last_home = _home_now()  # of the test before this one


def _own_home() -> Path:
    return _homes.get(threading.current_thread()) or _home_now()


def leave_behind(home: Path) -> None:
    """A test begins, with `home`: every other thread that runs by now belongs to the one before."""
    global _last_home
    for t in threading.enumerate():
        if t is not threading.current_thread():
            _homes.setdefault(t, _last_home)
    _last_home = home


alice.config.alice_home = _own_home

# An open microphone listens to what the computer plays as well (alice/voice/mixed_in.py): not on the machine of the tests.
from alice.voice import mixed_in, pc_sound  # noqa: E402


def _no_outputs():
    raise pc_sound.NoSound("a test")


mixed_in.OUTPUTS._opener = _no_outputs

from alice.config import Config, default_config_dict  # noqa: E402
from alice import state_file  # noqa: E402

state_file.SETTLE = 0.0  # the files that tests damage are at rest at once

from alice.providers.openai_compat import ChatResult, ProviderError, normalize_message  # noqa: E402

# A test that replaces a function of the standard library (time.sleep, os.replace, subprocess.run) replaces it for the whole
# process, and threads that an earlier test left behind (daemons; some wait for minutes) got the fake too: their sleeps
# stood in the test's list, their looks at the clock moved it on, their saved file was the one that had to fail, and the
# test failed now and then on a busy machine (#1682). Those threads keep the real function.
import functools  # noqa: E402
import importlib.machinery  # noqa: E402
import inspect  # noqa: E402
import sys  # noqa: E402
import types  # noqa: E402

_left_behind: set[threading.Thread] = set()
_real_setattr = pytest.MonkeyPatch.setattr
_FUNCTIONS = (types.FunctionType, types.MethodType, types.BuiltinFunctionType, functools.partial)


def _of_the_standard_library(owner: Any) -> bool:
    name = owner.__name__ if inspect.ismodule(owner) else owner.__module__ if inspect.isclass(owner) else ""
    return name.partition(".")[0] in sys.stdlib_module_names


def _for_this_test_only(real: Callable[..., Any], fake: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fake)
    def call(*a: Any, **kw: Any) -> Any:
        return (real if threading.current_thread() in _left_behind else fake)(*a, **kw)

    call.replaces = real  # type: ignore[attr-defined]
    return call


def _setattr(self, *a, **kw):
    before = len(self._setattr)
    _real_setattr(self, *a, **kw)
    if len(self._setattr) == before:
        return
    owner, name, old = self._setattr[-1]
    fake = inspect.getattr_static(owner, name, None)
    kinds = types.FunctionType if inspect.isclass(owner) else _FUNCTIONS  # in a class anything else has no self to pass on
    if (_of_the_standard_library(owner) and isinstance(fake, kinds) and isinstance(old, (*_FUNCTIONS, type))
            and not hasattr(fake, "replaces") and not inspect.iscoroutinefunction(fake)
            and getattr(fake, "__globals__", None) is not globals()):  # this file's own guards hold for every thread
        setattr(owner, name, _for_this_test_only(getattr(old, "replaces", old), fake))


pytest.MonkeyPatch.setattr = _setattr  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def threads_left_behind():
    """Which threads are not this test's own."""
    _left_behind.clear()
    _left_behind.update(t for t in threading.enumerate() if t is not threading.current_thread())
    yield


@pytest.fixture(autouse=True)
def no_real_esc_listener(request, monkeypatch):
    """Tests run commands that listen for Esc twice on the real keyboard. Where that can't be had (no pynput), the reason
    stayed in the process's one kill switch, and every later test that acts was refused."""
    from alice.safety import killswitch

    monkeypatch.setattr(killswitch.global_kill_switch, "problem", "")
    if "kill" not in request.path.name and request.path.name != "test_her_own_limits.py":
        monkeypatch.setattr(killswitch, "listen", lambda cfg: None)


@pytest.fixture(autouse=True)
def nothing_left_said():
    """What one test has ALICE say beside the pointer is over with it: the next "stop" would take words off the screen
    that nobody said (#1682)."""
    from alice.hud.companion import ALICE

    yield
    with ALICE._wake:
        ALICE._next, ALICE._words, ALICE._open, ALICE._said = None, False, False, ""


# A hung test must fail with its name instead of holding the CI job until it is cancelled (#966: py3.13 sat at 98%
# for 16 minutes, and faulthandler's dump stopped at 100 threads, before the test's own thread). After HANG_LIMIT
# seconds the watchdog prints the test's id and the stack of the thread running it, then ends the worker: xdist then
# reports "worker crashed while running <test id>" and goes on with the rest. Only in xdist workers and on CI by
# default (a plain local run would lose its whole report); ALICE_TEST_HANG_LIMIT=<seconds> sets it, 0 turns it off.
def _hang_limit(env: dict[str, str] | None = None) -> float:
    env = dict(os.environ) if env is None else env
    raw = (env.get("ALICE_TEST_HANG_LIMIT") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            return 0.0  # "off", "5m": a value that is not a number turns it off instead of breaking collection
    return 300.0 if (env.get("PYTEST_XDIST_WORKER") or env.get("CI")) else 0.0


HANG_LIMIT = _hang_limit()


def _hang_report(nodeid: str, ident: int) -> str:
    import sys
    import threading
    import traceback

    frame = sys._current_frames().get(ident)
    stack = "".join(traceback.format_stack(frame, limit=-40)) if frame else "(thread gone)\n"
    others = sorted(t.name for t in threading.enumerate() if t.ident != ident)
    return (f"\n\n=== HUNG TEST: {nodeid} still running after {HANG_LIMIT:.0f} s ===\n{stack}"
            f"--- {len(others)} other threads: {', '.join(others[:60])}\n")


# Folders of a run that was killed, or ended by the watchdog above without a controller; also those from before #1967,
# which had no process id in their names.
LEFT_BEHIND = re.compile(r"alice-tests-(?:(?P<pid>\d{1,9})-|appdata-|config-)?[a-z0-9_]{8}")

# What a test started with the programs that are really on this computer. An audit hook hears only the real functions,
# not a test's fakes, and nothing in a test can take it away.
_opened: list[str] = []
_OPENERS = re.compile(r"(xdg-open|gtk-launch|explorer|chrome|google-chrome|chromium|chromium-browser|msedge|microsoft-edge|firefox|"
                      r"opera|brave|brave-browser|vivaldi|iexplore" + ("|open" if sys.platform == "darwin" else "") + r")(\.exe)?", re.I)

# cmd.exe's own start, as the first command of the line or a later one
_START = re.compile(r"""\s/[ck](?:.*[&|(])?[\s"@]*start(?:[\s/"]|$)""", re.I | re.S)


def _starts_a_browser(event: str, args: tuple[Any, ...]) -> str:
    """What is about to be opened with a browser, or with whatever program the computer has for it. Else ""."""
    if event in ("webbrowser.open", "os.startfile"):
        return str(args[0])
    if event == "ctypes.dlsym":  # with two monitors desktop._start opens things this way, past a faked os.startfile
        return str(args[1]) if str(args[1]).startswith("ShellExecute") else ""
    if event != "subprocess.Popen":
        return ""
    command = args[1] if isinstance(args[1], str) else subprocess.list2cmdline(os.fsdecode(a) for a in args[1])
    program = re.match(r'\s*(?:"([^"]*)"|(\S*))', command)
    name = re.split(r"[\\/]", (program[1] or program[2]) if program else "")[-1]
    if name.lower() in ("cmd", "cmd.exe") and _START.search(command):
        return command[:200]
    if command.endswith(" run-driver") and name.lower() in ("node", "node.exe"):
        return "Playwright"  # which then starts a browser itself
    return command[:200] if _OPENERS.fullmatch(name) else ""


def _no_browser(event: str, args: tuple[Any, ...]) -> None:
    if what := _starts_a_browser(event, args):
        _opened.append(f"{what} (by the thread {threading.current_thread().name} of {_own_home().parent.name})")
        raise AssertionError(f"a test tried to open {what} on this computer")


class _NoBrowser(webbrowser.BaseBrowser):
    """The first one webbrowser tries. Without it a computer that has no browser (CI) says nothing of a test that opens one."""

    def open(self, url: str, new: int = 0, autoraise: bool = True) -> bool:
        sys.audit("webbrowser.open", url)
        return False


def _nothing_opened() -> None:
    """The refusal alone is not enough: in a thread, or where ALICE expects errors, nobody sees it."""
    if _opened:
        what = "; ".join(_opened)
        _opened.clear()
        pytest.fail(f"tests open nothing on this computer, neither a browser nor another program: {what}", pytrace=False)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    result = yield
    _nothing_opened()
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    result = yield
    _nothing_opened()
    return result


def pytest_configure(config):
    sys.addaudithook(_no_browser)  # not when a script takes its fakes from this file: those may open windows
    webbrowser.register("alice-tests", None, _NoBrowser(), preferred=True)
    if not hasattr(config, "workerinput"):
        temp_folders.sweep(LEFT_BEHIND, _system_temp)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    """pytest keeps the tmp_path folders of its last three runs, a few hundred MB each: only after a failure is there
    something to look at. Not its own setting for that, which deletes each one while the test's fakes still hold."""
    config = session.config
    made = getattr(getattr(config, "_tmp_path_factory", None), "_basetemp", None)
    if exitstatus == 0 and made and not config.option.basetemp and not hasattr(config, "workerinput"):
        _tmp_paths.append(made)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    import sys

    # Never under a debugger: sitting at a breakpoint for a while is not a hang.
    if HANG_LIMIT <= 0 or item.config.getoption("usepdb", False) or sys.gettrace() is not None:
        yield
        return
    import threading

    ident = threading.get_ident()
    # pytest captures fd 2 during a test; faulthandler keeps a copy of the real stderr, so write there. Without it
    # (-p no:faulthandler), suspend the capture and write to fd 2.
    fd = -1
    with contextlib.suppress(Exception):
        from _pytest.faulthandler import fault_handler_stderr_fd_key

        fd = item.config.stash[fault_handler_stderr_fd_key]
    capman = item.config.pluginmanager.getplugin("capturemanager")

    def fire():
        try:
            out = fd
            if out < 0:
                out = 2
                with contextlib.suppress(Exception):
                    capman.suspend_global_capture(in_=True)
            os.write(out, _hang_report(item.nodeid, ident).encode("utf-8", "replace"))
        finally:
            os._exit(3)

    timer = threading.Timer(HANG_LIMIT, fire)
    timer.daemon = True
    timer.name = "alice-test-watchdog"
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


# CI splits the suite into parallel jobs on the slow runners (#1468: one Windows job set every PR's wait time).
# ALICE_TEST_SHARD=<k>/<n> keeps every n-th test of the collection, starting at the k-th, so the n jobs together run
# each test exactly once. The order is the sorted test ids, not the collection order: every job and every xdist
# worker computes the same split, whatever plugins reorder. A value that is not k/n stops the run instead of quietly
# running nothing or everything.
def _shard(env: dict[str, str] | None = None) -> tuple[int, int] | None:
    env = dict(os.environ) if env is None else env
    raw = (env.get("ALICE_TEST_SHARD") or "").strip()
    if not raw:
        return None
    try:
        k, n = (int(x) for x in raw.split("/", 1))
    except ValueError:
        raise pytest.UsageError(f"ALICE_TEST_SHARD must look like 1/3, not {raw!r}") from None
    if not 1 <= k <= n:
        raise pytest.UsageError(f"ALICE_TEST_SHARD {raw!r}: the shard number must be between 1 and {n}")
    return k, n


def _in_shard(nodeids: list[str], k: int, n: int) -> set[str]:
    return {nid for i, nid in enumerate(sorted(nodeids)) if i % n == k - 1}


# pytest writes a test's id into PYTEST_CURRENT_TEST, and Windows takes no variable over 32,767 characters: the test
# errors there, and the error prints the whole environment, keys included.
ID_LIMIT = 10_000


def _too_long_ids(ids: list[str]) -> list[str]:
    """The starts of the ids over the limit, to name the test without printing all of it."""
    return [i[:120] for i in ids if len(i) > ID_LIMIT]


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session):
    """Not only while a test runs: a thread it left behind showed a real notification on the developer's desktop between
    two tests, when that test's patches were gone. (The test files have imported the real functions by now.) True: shown,
    so that no other way is tried."""
    from alice import winident

    winident.toast = lambda title, body="", on_click=None: True
    winident.register = lambda icon=None: False
    # Nor the media keys or the volume of this computer; here for the same reason, a sleep timer's thread waits for minutes.
    # tests/test_media_paths.py imported the real _press before this.
    from alice.extras import media

    media._press = lambda vk, times=1: None
    media._mac_key = lambda code: False
    media._set_level = lambda percent: None
    # The real clipboard: the core's clipboard history read it in tests that ran the core. One in memory instead, and no
    # Windows media session (nowplaying then says nothing is known). A test that needs either puts in its own.
    board = [""]
    clip = types.ModuleType("pyperclip")
    clip.__spec__ = importlib.machinery.ModuleSpec("pyperclip", None)
    clip.paste = lambda: board[0]  # type: ignore[attr-defined]
    clip.copy = lambda text: board.__setitem__(0, str(text))  # type: ignore[attr-defined]
    sys.modules["pyperclip"] = clip
    sys.modules["winrt.windows.media.control"] = None  # type: ignore[assignment]
    # Nor playerctl or AppleScript. tests/test_nowplaying.py and tests/test_media.py imported the real ones before this.
    from alice.extras import nowplaying

    nowplaying._playerctl = lambda *args: None
    nowplaying._osascript = lambda script: None
    media._run = lambda cmd: False  # the shutdown timer
    # Nor is this computer locked, put to sleep, restarted or darkened: every command of alice.home.pc fails, and so do
    # the Windows calls that lock, sleep, turn the screen off or set its brightness.
    from alice.home import pc

    pc.run = lambda cmd, timeout=15, encoding=None: subprocess.CompletedProcess(cmd, 1, "", "a test")
    if sys.platform == "win32":
        import ctypes

        user32 = ctypes.windll.user32
        post = user32.PostMessageW
        user32.LockWorkStation = lambda: 0
        user32.PostMessageW = lambda *a: 1 if a[1:3] == (0x0112, 0xF170) else post(*a)  # SC_MONITORPOWER
        ctypes.windll.powrprof.SetSuspendState = lambda *a: 0
        ctypes.windll.dxva2.SetVCPFeature = lambda *a: 0


def pytest_collection_modifyitems(config, items):
    if long := _too_long_ids([it.nodeid for it in items]):
        raise pytest.UsageError("give these parameters short ids=, their test ids are too long for Windows:\n" + "\n".join(long))
    shard = _shard()
    if shard is None:
        return
    keep = _in_shard([it.nodeid for it in items], *shard)
    dropped = [it for it in items if it.nodeid not in keep]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = [it for it in items if it.nodeid in keep]


@pytest.fixture(autouse=True)
def no_real_browser(monkeypatch):
    """Tests never start a real browser: web_fetch escalates blocked/empty pages to the stealth renderer, and a fake
    response in a test used to open real Edge windows ("Example Domain", "can't reach this page") on the desktop.
    Tests that exercise the renderer patch stealth.render themselves."""
    from alice.tools import stealth

    monkeypatch.setattr(stealth, "available", lambda: False)

    def no_render(*a, **k):
        raise stealth.RenderError("tests do not start a browser")

    monkeypatch.setattr(stealth, "render", no_render)


@pytest.fixture(autouse=True)
def no_real_hud(monkeypatch):
    """Tests never start a HUD process: Guide and Preview start one when none listens (#1557). Here a HUD "listens"
    exactly when a test set client.active, as before; otherwise nothing can be drawn. tests/test_hud_ondemand.py
    covers the real logic with its own fakes."""
    from alice.hud import client, ondemand

    def no_hud(port):
        raise AssertionError("a test tried to start a real HUD")

    monkeypatch.setattr(ondemand, "HUD", ondemand.OnDemandHud(listen=lambda port: client.active, make=no_hud,
                                                              unsupported=lambda: "tests open no HUD", watch=False))


@pytest.fixture(autouse=True)
def no_own_mouse(request, monkeypatch):
    """On Windows ALICE's own mouse is on by default and sends to the windows that are really there, past the fake
    pyautogui of a test, and the user's pointer may then move without being a takeover (#1747). Tests are about the real
    mouse, as on every other OS. tests/test_own_pointer.py has the own one, over a fake of the Windows calls, and
    tests/test_own_pointer_x11.py and tests/test_own_pointer_mac.py the ones for X11 and macOS."""
    from alice.modes import own

    monkeypatch.setattr(own, "_last", None)  # the hand of an earlier test isn't asked for its window
    if request.path.name not in ("test_own_pointer.py", "test_own_pointer_mac.py", "test_own_pointer_x11.py"):
        monkeypatch.setattr(own, "wanted", lambda config: False)
        monkeypatch.setattr(own, "_x11", lambda: False)  # nor does the start of ALICE look for one on the screen that is really there


@pytest.fixture(autouse=True)
def no_real_window_in_front(monkeypatch):
    """No test looks at the window that is really in front. With a 2048 game open there "scroll down" was an arrow key, past the
    actions a test had faked, and went into the user's game. A test that is about the windows gives its own."""
    from alice.reflex import instant

    monkeypatch.setattr(instant, "_windows", lambda: [])


@pytest.fixture(autouse=True)
def no_marks_left(monkeypatch):
    """What one test draws is not looked after in the next: the follower's own thread would go on taking pictures of the
    screen there, for as long as the marks live (#1679). In a test it sees no desktop at all."""
    from alice.hud.companion import ALICE
    from alice.hud.follow import Eyes

    monkeypatch.setattr(ALICE.follower, "eyes", Eyes())
    yield
    ALICE.follower.forget()


@pytest.fixture(autouse=True)
def no_watches_left(monkeypatch):
    """The app's watches and who listens to them live in the module: one that an earlier test left would report into the next."""
    from alice.tools import monitor

    monkeypatch.setattr(monitor, "_chats", {})
    monkeypatch.setattr(monitor, "_observers", [])


@pytest.fixture(autouse=True)
def no_project_left(monkeypatch):
    """A project goes on in threads of its own. One that a test left running asked the next test's fake model (the doctor's
    test counted its calls)."""
    from alice.team import Team

    started = []
    start = Team.start
    monkeypatch.setattr(Team, "start", lambda self, *a, **k: started.append(self) or start(self, *a, **k))
    yield
    for team in started:
        team.stop()
        for t in (team.lead_thread, *(m.thread for m in team.members.values())):
            if t is not None and t.ident:
                t.join(5)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "alice-home"
    leave_behind(home)
    monkeypatch.setenv("ALICE_HOME", str(home))
    from alice import sandbox

    monkeypatch.setattr(sandbox, "user_home", lambda: tmp_path / "user-home")  # no real ~/.ssh in the secret list
    from alice import plugins

    # Loaded plugins live in module globals, not under ALICE_HOME: a test that loads one (test_plugins.py) must not
    # leave it active for the next test on the same worker (it made test_setup_panel.py fail in random order).
    monkeypatch.setattr(plugins, "_ACTIVE", [])
    monkeypatch.setattr(plugins, "_ERRORS", [])
    from alice import i18n

    # Interface language: English unless a test sets it; a test that switches it (the "lang" action) must not leak.
    monkeypatch.delenv("ALICE_LANG", raising=False)
    # Speech: the voice tests are written with Turkish speech; a test about another speech language sets it itself.
    monkeypatch.setenv("ALICE_SPEECH_LANG", "tr")
    i18n.set_language(None)
    from alice import anticipate

    # Never touch the real Windows "Do Not Disturb" setting (it stayed on after a test switched to flight mode)
    monkeypatch.setattr(anticipate, "_wnf", lambda: None)
    monkeypatch.setattr(anticipate, "start_steam_silent", lambda root=None: False)
    from alice.tools import outcome

    monkeypatch.setattr(outcome, "IS_WIN", False)  # the post-action check must not look at real desktop windows
    from alice import winident

    # No real toast on the desktop, no write to the user's registry or shortcuts, and the test process keeps its own
    # AppUserModelID; tests of winident call the real functions they imported before this patch.
    monkeypatch.setattr(winident, "toast", lambda title, body="", on_click=None: False)
    monkeypatch.setattr(winident, "register", lambda icon=None: False)
    monkeypatch.setattr(winident, "stamp_shortcut", lambda paths, aumid=winident.AUMID: False)
    monkeypatch.setattr(winident, "set_process_id", lambda aumid=winident.AUMID: False)
    monkeypatch.setattr(winident, "open_alice", lambda: None)
    # claim() starts this in a thread, which can outlive the test and these patches: it then removed the launchers of
    # the ALICE installed on this PC, and her startup shortcut opened nothing.
    monkeypatch.setattr(winident, "_background_setup", lambda: None)
    from alice import winlauncher
    from alice.app import host as app_host

    # No alice-app.exe copies made next to the test interpreter, and none found from a developer's own install: every
    # test sees plain pythonw. Tests of winlauncher use the real functions they imported before this patch.
    monkeypatch.setattr(winlauncher, "ensure", lambda check=True: {})
    monkeypatch.setattr(winlauncher, "path", lambda role: None)
    monkeypatch.setattr(app_host, "OWNER", None)
    from alice.app import attach as app_attach

    # `alice app` on Windows hands the window to the core and starts one when none runs (#1198): a test must never
    # start a real core. Tests of handed_to_core call the real function they imported before this patch.
    monkeypatch.setattr(app_attach, "handed_to_core", lambda: False)
    monkeypatch.delenv("ALICE_OPEN_WINDOW", raising=False)
    from alice.providers import chatgpt

    # A saved ChatGPT model list without a date counts as old and is read again from chatgpt.com in the background,
    # and that read held the lock the next test on the worker needed. Tests about the age set it themselves.
    monkeypatch.setattr(chatgpt, "MODELS_MAX_AGE", float("inf"))
    from alice import plugins

    # Loaded plugins are module state: one test's scaffold plugin ("hava_durumu") showed up in the setup panel's
    # plugin list of a later test on the same worker.
    monkeypatch.setattr(plugins, "_ACTIVE", [])
    monkeypatch.setattr(plugins, "_ERRORS", [])
    for k in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY", "CEREBRAS_API_KEY",
              "TYPESAFE_API_KEY", "MISTRAL_API_KEY", "SAMBANOVA_API_KEY", "GITHUB_MODELS_TOKEN", "ZAI_API_KEY",
              "COHERE_API_KEY", "AI_GATEWAY_API_KEY", "ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "HF_TOKEN",
              "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    import os
    import re

    for k in [k for k in os.environ if re.fullmatch(r"[A-Z_]+_API_(KEY|TOKEN)_\d+", k)]:
        monkeypatch.delenv(k, raising=False)  # extra keys of a key pool (GEMINI_API_KEY_2...)
    return home


@pytest.fixture(autouse=True)
def close_sqlite_stores(monkeypatch):
    """Close the SQLite stores a test opened when it ends (ResourceWarning: unclosed database)."""
    from alice.core.store import Store

    opened: list[Any] = []
    def init(self, *a, _orig=Store.__init__, **kw):
        _orig(self, *a, **kw)
        opened.append(self)
    monkeypatch.setattr(Store, "__init__", init)
    yield
    for s in opened:
        try:
            s.close()
        except Exception:  # noqa: BLE001
            pass


@pytest.fixture(autouse=True)
def clear_reflex_decision_cache():
    """The reflex S1 decision cache is process-wide (#1359): a decision cached in one test must not answer another."""
    from alice.reflex.router import decision_cache

    decision_cache.invalidate()
    yield
    decision_cache.invalidate()


@pytest.fixture(autouse=True)
def no_project_scan(monkeypatch):
    """Tests must not scan the real home folder (or other drives on Windows) for projects."""
    from alice import projects

    monkeypatch.setattr(projects, "enabled", lambda cfg=None: False)


@pytest.fixture(autouse=True)
def no_real_package_install(monkeypatch):
    """On start, `alice core run` installs missing packages in the background with a real `pip install -e .[...]`.
    In tests that start the core, this really installed into the checkout, took minutes and changed the test
    environment. Tests of deps.heal pass their own fake `run`; the background version is turned off here."""
    import threading

    from alice import deps, updater

    monkeypatch.setattr(deps, "heal_in_background", lambda log=None: threading.Thread(target=lambda: None))
    monkeypatch.setattr(updater, "install_deps", lambda repo, emit=None: True)


@pytest.fixture(autouse=True)
def no_google_calls(monkeypatch, tmp_path):
    """A Gemini Live call (alice/app/call_gemini.py, alice/voice/live.py) asks Google in the background which models the
    key has, and makes its filler sounds with Gemini TTS. With the test key both went to the real Google. The model
    list now comes back as if offline, and fillers are made with no voice. tests/test_one_model.py passes its own
    `get` to live_models.look."""
    import httpx

    from alice.voice import fillers, live_models

    def offline(*_a, **_kw):
        raise httpx.ConnectError("tests never reach Google")

    look = live_models.look
    monkeypatch.setattr(live_models, "look", lambda key, get=None: look(key, get or offline))
    monkeypatch.setattr(fillers, "gemini_fillers", lambda cfg, voice, key: fillers.Fillers(voice, None, tmp_path))


class _OfflineHttpx(types.ModuleType):
    """httpx as alice/app/cliproxy_setup.py sees it in tests: a request to GitHub fails the test that made it.
    Everything else is httpx's own, and a test's fake Client or stream (monkeypatch.setattr(cs.httpx, ...)) wins."""

    def __getattr__(self, name: str) -> Any:
        import httpx

        return getattr(httpx, name)

    @staticmethod
    def Client(*_a: Any, **_kw: Any) -> Any:  # noqa: N802 - httpx's own name
        raise AssertionError("a test asked GitHub for CLIProxyAPI: fake the release, the checksums and the download")

    @staticmethod
    def stream(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("a test downloaded CLIProxyAPI from GitHub: fake the download")


@pytest.fixture(autouse=True)
def google_by_the_api(monkeypatch):
    """Google's actions go to the API, which the tests fake, as after its MCP servers refused; test_google_mcp.py undoes it."""
    import datetime

    from alice.connect import google_mcp

    monkeypatch.setattr(google_mcp, "API_ENDS", datetime.date.max)
    monkeypatch.setattr(google_mcp, "_modern", {})
    monkeypatch.setattr(google_mcp, "_refused", dict.fromkeys(google_mcp.SERVERS, float("inf")))


@pytest.fixture(autouse=True)
def no_shared_google_client(monkeypatch):
    """Nobody asks the real account server for ALICE's Google client; test_shared_google.py undoes it."""
    from alice.connect import shared_google

    monkeypatch.setattr(shared_google, "_known", (float("inf"), {}))


@pytest.fixture(autouse=True, scope="session")
def no_cliproxy_download():
    """A test that builds the app server must not download CLIProxyAPI from GitHub and start it. Session-wide, so a
    server that a module- or class-scoped fixture starts (before any test's own fixtures run) is covered too: the one of
    tests/test_web_page.py asked GitHub for the release (#1818). Tests of start_in_background keep the real one, taken
    at import time; tests of the installer fake httpx's Client and stream, or the release and download, themselves."""
    from alice.app import cliproxy, cliproxy_setup

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cliproxy, "start_in_background", lambda install=False, version="": None)
        mp.setattr(cliproxy_setup, "httpx", _OfflineHttpx("httpx"))
        yield


@pytest.fixture(autouse=True)
def no_real_readiness_preflight(monkeypatch):
    """Screen tools ask the OS for permissions before a task (#1380); on a CI runner the answer is about the runner,
    not the test. tests/test_readiness.py turns it back on with fakes."""
    from alice.safety import readiness

    monkeypatch.setattr(readiness, "ENABLED", False)


@pytest.fixture(autouse=True)
def no_real_keyboard(monkeypatch):
    """Tests must not send real keyboard input (on Windows send_unicode types into the window in front). A test can
    put in its own fake."""
    from alice.tools import computer

    monkeypatch.setattr(computer, "send_unicode", lambda text, pace=0.01: False)
    monkeypatch.setattr(computer, "unpark_mouse", lambda x, y: False)  # and must not move the real mouse
    from alice.modes import drive

    # nor listen to the real mouse and keyboard (the Drive takeover guard, #1375), nor keep a takeover between tests
    monkeypatch.setattr(drive.UserTakeoverMonitor, "listen", lambda self: False)
    drive.monitor.reset()
    drive.monitor.disarm()
    monkeypatch.setattr(drive.monitor, "tag", drive.InjectedInputTag())  # no grace left from an earlier test's input


@pytest.fixture(autouse=True)
def clear_web_cache(monkeypatch):
    """web_fetch/web_search and connector caches must not leak between tests, and retries must not wait."""
    from alice.connect import runner
    from alice.tools import web

    web.cache_clear()
    runner.cache_clear()
    monkeypatch.setattr(runner, "_sleep", lambda s: None)
    yield
    web.cache_clear()
    runner.cache_clear()


@contextlib.contextmanager
def stopping_nowplaying_watchers():
    """Stops every now-playing watcher started inside the block, and waits for its thread to end.

    `alice core run` with the HUD on starts nowplaying.Watcher, which polls the real media session every few seconds
    (osascript on macOS) and is never stopped. Left running, its next poll landed inside a later test in the same
    xdist worker that had replaced subprocess.Popen (tests/test_tts_engines.py), and that test saw a stray call."""
    import threading

    from alice.extras import nowplaying

    started: list[Any] = []
    threads: list[threading.Thread] = []
    real_start = nowplaying.Watcher.start

    def start(self):
        before = set(threading.enumerate())
        started.append(self)
        out = real_start(self)
        threads.extend(t for t in threading.enumerate() if t not in before and t.name == "alice-nowplaying")
        return out

    nowplaying.Watcher.start = start  # type: ignore[method-assign]
    try:
        yield started
    finally:
        nowplaying.Watcher.start = real_start  # type: ignore[method-assign]
        for w in started:
            w.stop()
        for t in threads:
            t.join(timeout=10)  # a poll already under way finishes here, not inside the next test


@pytest.fixture(autouse=True)
def stop_voice_assistants(monkeypatch):
    """Every VoiceAssistant starts two worker threads that wait on its queues until stop(). Most voice tests never
    call it, so about 100 of them piled up in one xdist worker, and a hang's faulthandler dump stopped at 100 threads
    before the stuck test's own stack (#1048). Stop each one after its test and wait for its threads; this fixture
    asks for monkeypatch so it runs before the test's patches are undone and a sentence still being handled ends with
    the test's fakes."""
    from alice.voice.assistant import VoiceAssistant

    made: list[Any] = []
    real_init = VoiceAssistant.__init__

    def init(self, *a, **kw):
        made.append(self)
        real_init(self, *a, **kw)

    monkeypatch.setattr(VoiceAssistant, "__init__", init)
    yield made
    for va in made:
        with contextlib.suppress(Exception):  # a test that broke its fake speaker must not hide its own failure
            va.stop()
    for va in made:
        for t in getattr(va, "_threads", ()):
            t.join(timeout=10)


@pytest.fixture(autouse=True)
def stop_nowplaying_watchers():
    with stopping_nowplaying_watchers():
        yield


@pytest.fixture(autouse=True)
def end_open_calls(monkeypatch):
    """A call a test leaves open keeps taking the voice floor, and `alice_home()` is by then the next test's (#1648)."""
    import threading

    from alice.app.call import CallManager

    calls, has_floor = [], CallManager._has_floor

    def remember(self, c):
        calls.append(c)
        has_floor(self, c)

    monkeypatch.setattr(CallManager, "_has_floor", remember)
    yield
    for c in calls:
        c.state = "ended"
        c.stop.set()
    for t in threading.enumerate() if calls else ():
        if t.name == "alice-call-floor":
            t.join(5)


def rm_rf(name: str) -> str:
    """A recursive delete command: PowerShell on Windows, bash elsewhere."""
    import sys
    return f"Remove-Item -Recurse -Force {name}" if sys.platform == "win32" else f"rm -rf {name}"


class FakeProvider:
    """A fake provider that returns the next reply or error from its script."""

    def __init__(self, name: str, script: list[Any] | Callable[..., Any]):
        self.name = name
        self.script = script
        self.calls: list[dict[str, Any]] = []

    def chat(self, model, messages, tools=None, **kw) -> ChatResult:
        self.calls.append({"model": model, "messages": messages, "tools": tools, **kw})
        item = self.script(model, messages, tools, **kw) if callable(self.script) else self.script.pop(0)
        if isinstance(item, ProviderError):
            raise item
        if isinstance(item, str):
            item = {"content": item}
        item = dict(item)
        finish = str(item.pop("_finish", ""))  # "length": as if the reply was cut at the output limit
        return ChatResult(normalize_message(item), self.name, model, {"prompt_tokens": 10, "completion_tokens": 5},
                          finish=finish)


def patch_turn(monkeypatch, workdir: Path, fake: Callable[..., Any]) -> None:
    """Replace Agent.run_turn with `fake` for this test's chats only (#1458).

    run_turn has to be patched on the class (the app makes its agents itself), and then every Agent in the process runs
    the fake, also a chat that an earlier test on the same xdist worker left running (a late delivery, a resume, a
    background chat winding down). Its turn was counted as this test's or took one of its scripted answers (#1443,
    #1456). Only agents working in this test's folder run `fake`; any other returns at once with no answer."""
    from alice.agent import Agent

    root = Path(workdir).resolve()

    def turn(self, *args: Any, **kw: Any) -> Any:
        if Path(self.ctx.cwd).resolve() != root:
            return ""
        return fake(self, *args, **kw)

    monkeypatch.setattr(Agent, "run_turn", turn)


def make_config(roles: dict[str, list[str]], providers: dict[str, dict] | None = None, **agent) -> Config:
    data = default_config_dict()
    data["roles"] = roles
    data["providers"] = providers or {
        "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 100000},
        "b": {"base_url": "http://b", "api_key_env": "", "max_input_tokens": 100000, "vision_models": ["*"]},
    }
    data["models"] = {}
    data["decider"]["chain"] = ["llm:fast"]
    # Background jobs that call the model must not take the fake model's scripted replies: memory extraction, BUDDY
    # chatter, suggestions. Set, not setdefault: the default config has suggestions on, so a setdefault left them on and
    # a suggestion thread asked the fake model after every turn, even after its test had ended (#1819).
    data.setdefault("memory", {})["auto_extract"] = False
    data.setdefault("buddy", {})["chatter"] = False
    data.setdefault("agent", {})["suggestions"] = False
    data.setdefault("voice", {})["call_live"] = False  # calls must not connect to the real Realtime proxy
    data["agent"]["verify_claims"] = False  # the claim check would take the fake model's replies too: tests turn it on
    data["agent"].update(agent)
    return Config(data)


def tool_call(name: str, args: dict, cid: str = "c1") -> dict:
    return {"content": "", "tool_calls": [{"id": cid, "type": "function",
                                           "function": {"name": name, "arguments": json.dumps(args)}}]}


@pytest.fixture
def workdir(tmp_path) -> Path:
    d = tmp_path / "work"
    d.mkdir()
    return d


def patch_sleep(monkeypatch, module, fn) -> None:
    """Replace only the time.sleep that `module` sees. `monkeypatch.setattr(module.time, "sleep", ...)` replaces
    time.sleep for the whole process: in a parallel run (pytest-xdist) the worker's own threads also hit the fake
    sleep, and a fake sleep that raises KeyboardInterrupt kills the worker."""
    import time as real_time
    from types import SimpleNamespace

    fake = SimpleNamespace(**{k: getattr(real_time, k) for k in dir(real_time) if not k.startswith("_")})
    fake.sleep = fn
    monkeypatch.setattr(module, "time", fake)
