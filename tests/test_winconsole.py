"""Console children of ALICE never open a window of their own on Windows (#992)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from alice import winconsole as wc
from alice.winconsole import CREATE_NEW_CONSOLE, CREATE_NO_WINDOW, DETACHED_PROCESS

NEW_GROUP = 0x00000200


@pytest.mark.parametrize(("flags", "has_console", "want"), [
    (0, False, CREATE_NO_WINDOW),  # pythonw core starting cmd/git/PowerShell: the popup this fixes
    (None, False, CREATE_NO_WINDOW),
    (NEW_GROUP, False, NEW_GROUP | CREATE_NO_WINDOW),
    (CREATE_NO_WINDOW, False, CREATE_NO_WINDOW),
    (0, True, 0),  # started from a terminal: the child shares it and prints there, as before
    (NEW_GROUP, True, NEW_GROUP),
    (DETACHED_PROCESS | NEW_GROUP, True, CREATE_NO_WINDOW | NEW_GROUP),  # its own children would pop up otherwise
    (DETACHED_PROCESS | NEW_GROUP | CREATE_NO_WINDOW, False, CREATE_NO_WINDOW | NEW_GROUP),
    (CREATE_NEW_CONSOLE, False, CREATE_NEW_CONSOLE),  # an explicit visible console stays visible
    (CREATE_NEW_CONSOLE | NEW_GROUP, True, CREATE_NEW_CONSOLE | NEW_GROUP),
])
def test_hidden_flags(flags, has_console, want):
    assert wc.hidden_flags(flags, has_console) == want


def test_wrap_rewrites_only_the_flags_argument():
    seen = []

    def create(*args):
        seen.append(args)
        return "handles"

    wrapped = wc.wrap(create, lambda: False)
    assert wrapped("app", "cmd /c x", None, None, 1, NEW_GROUP, {"A": "1"}, "C:\\", "si") == "handles"
    assert seen == [("app", "cmd /c x", None, None, 1, NEW_GROUP | CREATE_NO_WINDOW, {"A": "1"}, "C:\\", "si")]


def test_wrap_asks_for_the_console_on_every_start():
    # A process can attach or free a console after start-up, so the answer is not cached.
    answers = iter([False, True])
    seen = []
    wrapped = wc.wrap(lambda *a: seen.append(a[wc.FLAGS_ARG]), lambda: next(answers))
    wrapped("a", "b", None, None, 0, 0, None, None, None)
    wrapped("a", "b", None, None, 0, 0, None, None, None)
    assert seen == [CREATE_NO_WINDOW, 0]


def test_wrap_leaves_short_calls_alone_and_wraps_once():
    seen = []

    def create(*args):
        seen.append(args)

    wrapped = wc.wrap(create, lambda: False)
    wrapped("a", "b")
    assert seen == [("a", "b")]
    assert wc.wrap(wrapped, lambda: False) is wrapped  # importing alice twice must not stack wrappers
    assert wrapped.__wrapped__ is create


def test_install_is_windows_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert wc.install() is False


def test_package_import_installs_it_on_windows():
    # The guard must be in place before any ALICE module starts a process, whatever the entry point
    # (python -m alice, the alice script, python -m alice.voice.tts_server ...): so alice/__init__.py installs it.
    src = (Path(wc.__file__).parent / "__init__.py").read_text(encoding="utf-8")
    assert "winconsole" in src and "install()" in src and 'platform == "win32"' in src


win_only = pytest.mark.skipif(sys.platform != "win32", reason="CreateProcess is Windows only")


@pytest.fixture
def spy_create(monkeypatch):
    """Record the flags each launch hands to CreateProcess, as the core would with no console, and start nothing."""
    import _winapi

    seen: list[int] = []

    class Stop(Exception):
        pass

    def spy(*args):
        seen.append(args[wc.FLAGS_ARG])
        raise Stop

    monkeypatch.setattr(wc, "has_console", lambda: False)
    monkeypatch.setattr(_winapi, "CreateProcess", spy)
    assert wc.install()
    return seen, Stop


@win_only
def test_package_import_wrapped_create_process():
    import _winapi

    assert getattr(_winapi.CreateProcess, "_alice_no_window", False)


@win_only
def test_subprocess_launch_gets_no_window(spy_create):
    seen, stop = spy_create
    with pytest.raises(stop):
        subprocess.run(["cmd", "/c", "exit", "0"], capture_output=True)
    with pytest.raises(stop):
        subprocess.Popen(["powershell", "-NoProfile", "-Command", "1"],
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    assert seen[0] & CREATE_NO_WINDOW
    assert seen[1] & CREATE_NO_WINDOW and not seen[1] & DETACHED_PROCESS and seen[1] & NEW_GROUP


@win_only
def test_asyncio_launch_gets_no_window(spy_create):
    seen, stop = spy_create

    async def launch():
        await asyncio.create_subprocess_exec("cmd", "/c", "exit", "0", stdout=asyncio.subprocess.PIPE)

    with pytest.raises(stop):
        asyncio.run(launch())
    assert seen and seen[0] & CREATE_NO_WINDOW


@win_only
def test_real_child_still_runs_and_reports(monkeypatch):
    # Hidden, but otherwise the same: output and the exit code come back.
    monkeypatch.setattr(wc, "has_console", lambda: False)
    r = subprocess.run(["cmd", "/c", "echo ok&& exit 3"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 3 and r.stdout.strip() == "ok"
